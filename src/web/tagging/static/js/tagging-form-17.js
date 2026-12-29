/**
 * Formulário de teste e etiquetagem: o que só o teste tem, na ordem da tela.
 *
 * 1. Etiquetas: faixas (primeira + quantidade) conferidas contra os lotes da
 *    permissão e contra as já usadas em outros testes.
 * 2. Homologação: o número aparece com "Sim" e é repetido nas observações.
 * 3. Tipo de equipamento "Outros": o tipo aparece com "Outros" e é repetido
 *    nas observações.
 * 4. Licença "UTE": aparece o campo que indica a autorização.
 *
 * Fiscais, entidade, responsáveis, emissões de RF e anexos ficam em
 * common/static/js/record-form-<n>.js, carregado antes deste arquivo, que
 * expõe as utilidades em window.RecordForm.
 */
(function () {
    "use strict";

    const recordForm = window.RecordForm;
    if (!recordForm || recordForm.form.id !== "formulario-teste") {
        return;
    }
    const form = recordForm.form;
    const hiddenInput = recordForm.hiddenInput;
    const removeButton = recordForm.removeButton;
    const onRemoveClick = recordForm.onRemoveClick;
    const addOnEnter = recordForm.addOnEnter;

    // --- 1. Etiquetas ---
    // Cadastradas por faixa: a primeira, como impressa, e quantas seguem dela. Cada
    // faixa vira um chip com um input hidden "label_codes" por etiqueta, mantendo os
    // zeros à esquerda da primeira (00009 + 3 = 00009, 00010, 00011). Várias
    // faixas podem somar a quantidade de equipamentos (ex.: 00001 + 10 e 00031 + 10).
    const labelInput = document.getElementById("etiqueta-numero");
    const labelCount = document.getElementById("etiqueta-quantidade");
    const labelList = document.getElementById("etiquetas-lista");
    const quantity = document.getElementById("quantidade-equipamento");
    const labelCounter = document.getElementById("etiquetas-contagem");
    const labelError = document.getElementById("etiqueta-erro");
    const labelRangeHint = document.getElementById("etiqueta-faixa");
    const permissionRadios = Array.from(form.querySelectorAll('input[name="permission_code"]'));
    // A quantidade da faixa sugere o que falta, até o fiscal digitar outra.
    let labelCountTyped = false;

    /**
     * Numeração dos lotes da permissão marcada, vinda de data-faixas.
     * @returns {number[][]|null} Pares [inicial, final], ou null sem permissão marcada.
     */
    function permissionRanges() {
        const checked = permissionRadios.find(function (radio) { return radio.checked; });
        return checked ? JSON.parse(checked.dataset.faixas || "[]") : null;
    }

    /**
     * Diz se o número cai num lote da permissão marcada.
     * @param {number[][]} ranges Pares [inicial, final].
     * @param {number} number Número da etiqueta.
     * @returns {boolean} Verdadeiro se couber em algum lote.
     */
    function inRanges(ranges, number) {
        return ranges.some(function (range) { return range[0] <= number && number <= range[1]; });
    }

    /**
     * Mostra a faixa aceita para a permissão e avisa das etiquetas já na
     * lista que ficaram fora dela.
     */
    function refreshPermission() {
        const ranges = permissionRanges();
        if (!ranges) {
            labelRangeHint.textContent = "Escolha a permissão para ver a faixa de etiquetas aceita.";
            return;
        }
        labelRangeHint.textContent = "Faixa aceita: " + ranges.map(function (range) {
            return range[0] + " a " + range[1];
        }).join("; ") + ".";
        const outside = Array.from(labelList.querySelectorAll('input[name="label_codes"]'), function (input) {
            return input.value;
        }).filter(function (code) { return !inRanges(ranges, Number(code)); });
        labelError.textContent = outside.length
            ? "Fora da faixa desta permissão: " + outside.slice(0, 5).join(", ")
                + (outside.length > 5 ? "…" : "") + ". Remova essas etiquetas ou troque a permissão."
            : "";
    }

    /** @returns {number} Etiquetas já na lista. */
    function labelTotal() {
        return labelList.querySelectorAll('input[name="label_codes"]').length;
    }

    /**
     * Etiquetas da lista sem as da faixa em edição, que a nova vai substituir.
     * @returns {HTMLInputElement[]} Inputs "label_codes".
     */
    function otherLabels() {
        return Array.from(labelList.querySelectorAll('input[name="label_codes"]')).filter(function (input) {
            return input.closest("li") !== labelEditor.current();
        });
    }

    /** @returns {number} Quantidade de equipamentos informada, ou 0. */
    function expectedLabels() {
        return Number(quantity.value) || 0;
    }

    /**
     * Monta as etiquetas de uma faixa, com o número de dígitos da primeira.
     * @param {string} first Primeira etiqueta, só dígitos.
     * @param {number} count Quantas etiquetas.
     * @returns {string[]} Etiquetas em ordem.
     */
    function labelRange(first, count) {
        const start = Number(first);
        const codes = [];
        for (let offset = 0; offset < count; offset += 1) {
            codes.push(String(start + offset).padStart(first.length, "0"));
        }
        return codes;
    }

    /**
     * Confere a faixa digitada.
     * @param {string} first Primeira etiqueta.
     * @param {number} count Quantidade da faixa.
     * @returns {string} Mensagem de erro, ou vazio se a faixa puder entrar.
     */
    function labelRangeError(first, count) {
        if (!/^[0-9]+$/.test(first)) {
            return "Informe a primeira etiqueta só com números, como impressa no rolo.";
        }
        if (!Number.isInteger(count) || count < 1) {
            return "Informe quantas etiquetas a faixa tem.";
        }
        const ranges = permissionRanges();
        if (!ranges) {
            return "Escolha a permissão das etiquetas.";
        }
        const outside = labelRange(first, count).find(function (code) {
            return !inRanges(ranges, Number(code));
        });
        if (outside) {
            return "A etiqueta " + outside + " fica fora da faixa desta permissão.";
        }
        const missing = expectedLabels() - otherLabels().length;
        if (expectedLabels() > 0 && count > missing) {
            return missing > 0
                ? "Faltam só " + missing + (missing === 1 ? " etiqueta" : " etiquetas")
                    + " para os " + expectedLabels() + " equipamentos."
                : "Já há uma etiqueta para cada equipamento.";
        }
        const used = new Set(otherLabels().map(function (input) { return Number(input.value); }));
        const repeated = labelRange(first, count).find(function (code) {
            return used.has(Number(code));
        });
        return repeated ? "A etiqueta " + repeated + " já está na lista." : "";
    }

    // --- Desenho das etiquetas ---
    // Cada <template class="etiqueta-modelo"> traz o desenho de um lote do evento, feito
    // pelo servidor (label_svg.html); aqui só entra o número.
    const labelModels = Array.from(form.querySelectorAll("template.etiqueta-modelo"));
    const labelPreview = document.getElementById("etiqueta-previa");

    /**
     * Desenha uma etiqueta com o modelo do lote em que ela cai.
     * @param {string} code Número como impresso.
     * @returns {SVGElement|null} Desenho, ou null se nenhum lote tiver o número.
     */
    function drawLabel(code) {
        const number = Number(code);
        const model = labelModels.find(function (template) {
            return Number(template.dataset.inicial) <= number && number <= Number(template.dataset.final);
        });
        if (!model) {
            return null;
        }
        const drawing = model.content.querySelector("svg").cloneNode(true);
        drawing.querySelector("[data-numero]").textContent = code;
        // O número e a faixa já estão escritos ao lado, para o leitor de tela.
        drawing.removeAttribute("role");
        drawing.removeAttribute("aria-label");
        drawing.setAttribute("aria-hidden", "true");
        return drawing;
    }

    /**
     * Mostra a primeira e a última etiqueta de uma faixa.
     * @param {HTMLElement} box Caixa dos desenhos, esvaziada antes.
     * @param {string} first Primeira etiqueta.
     * @param {string} last Última etiqueta; igual à primeira numa faixa de uma só.
     */
    function drawRange(box, first, last) {
        const drawings = (first === last ? [first] : [first, last]).map(drawLabel).filter(Boolean);
        box.replaceChildren(...drawings);
    }

    /** Desenha a faixa que está sendo digitada; sem um número válido, limpa a prévia. */
    function refreshPreview() {
        const first = labelInput.value.trim();
        if (!/^[0-9]+$/.test(first)) {
            labelPreview.replaceChildren();
            return;
        }
        const count = Number(labelCount.value);
        const extra = Number.isInteger(count) && count > 1 ? count - 1 : 0;
        drawRange(labelPreview, first, String(Number(first) + extra).padStart(first.length, "0"));
    }

    /**
     * Acrescenta os desenhos ao item de uma faixa da lista.
     * @param {HTMLLIElement} item Item com os inputs hidden "label_codes".
     */
    function drawItem(item) {
        const inputs = item.querySelectorAll('input[name="label_codes"]');
        const box = document.createElement("div");
        box.className = "teste-etiqueta-desenhos";
        drawRange(box, inputs[0].value, inputs[inputs.length - 1].value);
        item.prepend(box);
    }

    function addLabels() {
        const first = labelInput.value.trim();
        const count = Number(labelCount.value);
        const error = labelRangeError(first, count);
        labelError.textContent = error;
        if (error) {
            (first ? labelCount : labelInput).focus();
            return;
        }
        const codes = labelRange(first, count);
        const text = count === 1 ? first : codes[0] + " a " + codes[count - 1] + " (" + count + ")";
        const item = document.createElement("li");
        const span = document.createElement("span");
        span.textContent = text;
        item.append(span);
        codes.forEach(function (code) {
            item.append(hiddenInput("label_codes", code));
        });
        item.append(window.EditableList.editButton("Editar etiquetas " + text), removeButton("Remover etiquetas " + text));
        drawItem(item);
        labelEditor.place(item, labelList);
        clearLabel();
        refreshUsedLabels();
        checkUsedLabels(item);
        labelInput.focus();
    }

    /** Esvazia a etiqueta digitada e volta a sugerir a quantidade que falta. */
    function clearLabel() {
        labelInput.value = "";
        labelCountTyped = false;
        labelError.textContent = "";
        refreshLabels();
    }

    const labelEditor = window.EditableList.setup({
        list: labelList,
        itemSelector: "li",
        getEntry: function () { return labelInput.closest(".teste-etiquetas-painel"); },
        getAddButton: function () { return document.getElementById("etiqueta-adicionar"); },
        fill: function (item) {
            const codes = item.querySelectorAll('input[name="label_codes"]');
            labelInput.value = codes[0].value;
            labelCount.value = String(codes.length);
            labelCountTyped = true;
            labelError.textContent = "";
            refreshPreview();
            labelInput.focus();
        },
        clear: clearLabel,
    });

    // Etiquetas repetidas: a numeração é única no evento e no grupo de eventos.
    // Cada faixa é conferida no servidor; a que tiver etiqueta já usada em outro
    // teste fica em vermelho (teste-etiqueta-usada) e impede o envio até sair
    // da lista. O servidor confere de novo ao gravar.
    const usedLabelsMessage = document.getElementById("etiquetas-repetidas");

    /** Junta numa mensagem as etiquetas repetidas de todas as faixas em vermelho. */
    function refreshUsedLabels() {
        const used = Array.from(labelList.querySelectorAll("li.teste-etiqueta-usada"), function (item) {
            return item.dataset.usadas;
        });
        usedLabelsMessage.textContent = used.length
            ? "Já usadas em outros testes do evento ou do grupo: " + used.join("; ")
                + ". Remova a faixa em vermelho."
            : "";
    }

    /**
     * Consulta no servidor se alguma etiqueta da faixa já está em outro teste.
     * Se a consulta falhar, a faixa fica como está: o servidor recusa ao gravar.
     * @param {HTMLLIElement} item Chip da faixa, com os inputs hidden "label_codes".
     */
    function checkUsedLabels(item) {
        const codes = Array.from(item.querySelectorAll('input[name="label_codes"]'), function (input) {
            return input.value;
        });
        if (!codes.length || !/^[0-9]+$/.test(codes[0])) {
            return;
        }
        const url = labelList.dataset.url
            + "?event_id=" + encodeURIComponent(labelList.dataset.evento)
            + "&first=" + Number(codes[0])
            + "&count=" + codes.length
            + (labelList.dataset.teste ? "&test_id=" + encodeURIComponent(labelList.dataset.teste) : "");
        fetch(url, { headers: { Accept: "application/json" } })
            .then(function (response) {
                if (!response.ok) {
                    throw new Error("HTTP " + response.status);
                }
                return response.json();
            })
            .then(function (used) {
                if (!item.isConnected) {
                    return;
                }
                const listed = used.slice(0, 5).map(function (label) {
                    return label.code + " (teste " + label.test_id + ")";
                }).join(", ") + (used.length > 5 ? " e mais " + (used.length - 5) : "");
                item.classList.toggle("teste-etiqueta-usada", used.length > 0);
                item.dataset.usadas = listed;
                item.title = used.length ? "Já usadas: " + listed : "";
                refreshUsedLabels();
            })
            .catch(function () {
                // Sem resposta, nada é marcado; a gravação confere de novo.
            });
    }

    /** Mostra "N de M", destaca a diferença e sugere a quantidade que falta. */
    function refreshLabels() {
        const total = labelTotal();
        const expected = expectedLabels();
        labelCounter.textContent = "(" + total + " de " + expected + ")";
        labelCounter.classList.toggle("teste-contagem-alerta", total !== expected);
        if (total === expected) {
            labelError.textContent = "";
        }
        if (!labelCountTyped) {
            labelCount.value = expected > total ? String(expected - total) : "";
        }
        refreshPreview();
    }

    document.getElementById("etiqueta-adicionar").addEventListener("click", addLabels);
    addOnEnter([labelInput, labelCount], addLabels);
    labelCount.addEventListener("input", function () {
        labelCountTyped = labelCount.value !== "";
        refreshPreview();
    });
    labelInput.addEventListener("input", refreshPreview);
    onRemoveClick(labelList, "li", function () {
        refreshLabels();
        refreshUsedLabels();
        labelInput.focus();
    });
    quantity.addEventListener("input", refreshLabels);
    permissionRadios.forEach(function (radio) {
        radio.addEventListener("change", refreshPermission);
    });
    refreshLabels();
    refreshPermission();
    labelList.querySelectorAll("li").forEach(drawItem);
    // Faixas que o servidor já desenhou (edição ou formulário devolvido com erro).
    if (!form.classList.contains("form-somente-leitura")) {
        labelList.querySelectorAll("li").forEach(checkUsedLabels);
    }

    // Confere as regras antes de enviar, para não perder a viagem ao servidor.
    // A conferência dos responsáveis (record-form) vem antes; se ela já barrou
    // o envio, o foco fica no campo dela.
    form.addEventListener("submit", function (event) {
        if (event.defaultPrevented) {
            return;
        }
        if (labelList.querySelector("li.teste-etiqueta-usada")) {
            event.preventDefault();
            refreshUsedLabels();
            labelInput.focus();
            return;
        }
        const total = labelTotal();
        const expected = expectedLabels();
        if (expected > 0 && total !== expected) {
            event.preventDefault();
            labelCounter.classList.add("teste-contagem-alerta");
            labelError.textContent = "Informe " + expected + (expected === 1 ? " etiqueta" : " etiquetas")
                + ", uma por equipamento. Há " + total + " na lista.";
            labelInput.focus();
        }
    });

    // --- 2. Homologação ---
    // Com "Sim", aparece o campo do número, que é obrigatório. O número é
    // repetido numa linha fixa no topo das observações: o textarea não a
    // contém, então ela só muda pelo campo do número.
    const approvalField = document.getElementById("homologacao-campo");
    const approvalInput = document.getElementById("homologacao-numero");
    const approvalLine = document.getElementById("observacao-homologacao");
    const approvalLineNumber = document.getElementById("observacao-homologacao-numero");
    const approvalRadios = Array.from(form.querySelectorAll('input[name="is_equipment_approved"]'));

    /** Mostra o campo com "Sim" e espelha o número nas observações. */
    function refreshApproval() {
        const approved = approvalRadios.some(function (radio) {
            return radio.checked && radio.value === "1";
        });
        approvalField.hidden = !approved;
        approvalInput.required = approved;
        const number = approved ? approvalInput.value.trim() : "";
        approvalLineNumber.textContent = number;
        approvalLine.hidden = !number;
    }

    approvalRadios.forEach(function (radio) {
        radio.addEventListener("change", function () {
            refreshApproval();
            if (radio.checked && radio.value === "1") {
                approvalInput.focus();
            }
        });
    });
    approvalInput.addEventListener("input", refreshApproval);
    refreshApproval();

    // --- 3. Tipo de equipamento "Outros" ---
    // Com "Outros", aparece o campo do tipo, que é obrigatório. Como o número
    // de homologação, o texto é repetido numa linha fixa no topo das observações.
    const equipmentType = document.getElementById("tipo-equipamento");
    const otherTypeField = document.getElementById("tipo-equipamento-outro-campo");
    const otherTypeInput = document.getElementById("tipo-equipamento-outro");
    const otherTypeLine = document.getElementById("observacao-tipo-equipamento");
    const otherTypeLineText = document.getElementById("observacao-tipo-equipamento-texto");

    /** Mostra o campo com "Outros" e espelha o texto nas observações. */
    function refreshOtherType() {
        const isOther = equipmentType.value === "OUTROS";
        otherTypeField.hidden = !isOther;
        otherTypeInput.required = isOther;
        const text = isOther ? otherTypeInput.value.trim() : "";
        otherTypeLineText.textContent = text;
        otherTypeLine.hidden = !text;
    }

    equipmentType.addEventListener("change", function () {
        refreshOtherType();
        if (equipmentType.value === "OUTROS") {
            otherTypeInput.focus();
        }
    });
    otherTypeInput.addEventListener("input", refreshOtherType);
    refreshOtherType();

    // --- 4. Licença "UTE" ---
    // O campo é opcional: o ato pode ainda não estar cadastrado. Com outra
    // licença, o servidor descarta a UTE escolhida antes.
    const uteField = document.getElementById("licenca-ute-campo");
    form.querySelectorAll('input[name="license_code"]').forEach(function (radio) {
        radio.addEventListener("change", function () {
            uteField.hidden = radio.value !== "UTE";
        });
    });
})();
