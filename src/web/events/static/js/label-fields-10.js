/**
 * Campos de etiquetas (events/partials/label_fields.html): cadastros de evento e de grupo,
 * faixas novas na consulta e página da arte.
 *
 * 1. Faixas: uma lista só, em que cada linha leva a permissão dela. A faixa
 *    digitada é conferida e acrescentada; o lápis a devolve aos campos
 *    (layout/static/js/editable-list-<n>.js). A página pode acrescentar uma
 *    conferência própria pela propriedade `findConflict` do elemento
 *    .etiquetas-faixas (event-form e event-group-batches).
 * 2. Aparência: padrão, modelo com cor e texto ou arquivo, com prévia. O desenho é
 *    do servidor (label_svg.html); aqui só o número da arte enviada muda de lugar.
 * 3. Blocos: liga as duas partes e confere o que falta antes do envio. Cada
 *    permissão tem a aparência dela, à mostra enquanto está escolhida; sem faixa
 *    da permissão, um aviso ocupa o lugar e a escolha não é enviada.
 *
 * `window.LabelFields` oferece a leitura e a regra das faixas aos outros scripts.
 */
(() => {
    "use strict";

    const PREVIEW_DELAY = 250;
    const MAX_NUMBER = 2147483647;

    // =========================================================================
    // 1. Faixas
    // =========================================================================

    /**
     * Cria um input hidden.
     * @param {string} name Nome do campo.
     * @param {string} value Valor enviado.
     * @returns {HTMLInputElement} Campo.
     */
    function hiddenInput(name, value) {
        const input = document.createElement("input");
        Object.assign(input, { type: "hidden", name, value });
        return input;
    }

    /**
     * Lê uma linha da lista.
     * @param {HTMLTableRowElement} row Linha com data-faixa.
     * @returns {{row: HTMLTableRowElement, scope: string, event: string,
     *     code: string, first: string, last: string}} Faixa como digitada.
     */
    function readRow(row) {
        const read = (name) => row.querySelector(`[name="label_${name}"]`)?.value ?? "";
        const first = read("initial_numbers");
        return {
            row,
            scope: read("scopes"),
            event: read("event_ids"),
            code: read("acronyms"),
            first,
            last: read("final_numbers") || first,
        };
    }

    /**
     * Lê as faixas da lista que serão enviadas.
     * @param {HTMLElement} box Elemento .etiquetas-faixas.
     * @returns {Array<object>} Faixas de readRow, sem as linhas escondidas.
     */
    function readRanges(box) {
        return Array.from(box.querySelectorAll("tr[data-faixa]:not([hidden])"), readRow);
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
        const pad = (number) => String(Number(number)).padStart(5, "0");
        return `${range.code.trim() || "sem prefixo"} (${pad(range.first)} a ${pad(range.last)})`;
    }

    /**
     * Indica se duas faixas valem no mesmo evento (LabelBatch.meets): só as de um
     * local ficam separadas, em eventos diferentes ou ainda sem evento.
     * @param {object} one Faixa.
     * @param {object} other Outra faixa.
     * @returns {boolean} True se um teste poderia achar as duas.
     */
    function meets(one, other) {
        const seat = ({ scope, event }) => ({ event: "este", waiting: event || "" })[scope];
        const [first, second] = [seat(one), seat(other)];
        if (first === undefined || second === undefined) return true;
        return first !== "" && first === second;
    }

    /**
     * Indica se as faixas repetem números onde as etiquetas se confundiriam: com
     * o mesmo prefixo, ou valendo num mesmo evento. É a regra do servidor
     * (LabelBatchWriter._check_overlap), que confere tudo de novo na gravação.
     * @param {object} one Faixa.
     * @param {object} other Outra faixa.
     * @returns {boolean} True se não podem coexistir.
     */
    function conflicts(one, other) {
        const isOverlap = Number(one.first) <= Number(other.last) && Number(other.first) <= Number(one.last);
        return isOverlap && (normalize(one.code) === normalize(other.code) || meets(one, other));
    }

    /**
     * Prepara a lista de faixas de um bloco.
     * @param {HTMLElement} box Elemento .etiquetas-faixas.
     * @param {() => void} onChange Avisa que as faixas ou o que é digitado mudou.
     * @returns {{add: () => boolean, isPending: () => boolean, scope: () => string,
     *     hasRanges: (scope: string) => boolean, sample: (scope: string) => object}}
     *     `add` acrescenta o que foi digitado; `sample`, a etiqueta da prévia da permissão.
     */
    function setupRanges(box, onChange) {
        const scopeSelect = box.querySelector(".etiquetas-entrada-permissao");
        const eventSelect = box.querySelector(".etiquetas-entrada-evento");
        const codeInput = box.querySelector(".etiquetas-entrada-prefixo");
        const firstInput = box.querySelector(".etiquetas-entrada-primeira");
        const lastInput = box.querySelector(".etiquetas-entrada-ultima");
        const inputs = [codeInput, firstInput, lastInput];
        const error = box.querySelector(".etiquetas-erro");
        const body = box.querySelector("tbody");

        /** @returns {object} O que está nos campos, no formato de readRow. */
        function typed() {
            const [code, first, last] = inputs.map((input) => input.value.trim().replace(/\s+/g, " "));
            const scope = scopeSelect.value;
            const event = scope === "waiting" ? eventSelect?.value ?? "" : "";
            return { scope, event, code, first, last: last || first };
        }

        /** Mostra o evento só na faixa de um local, que é a que pede o prefixo da sede. */
        function syncScope() {
            const isSeat = scopeSelect.value === "waiting";
            if (eventSelect) eventSelect.closest(".etiquetas-evento").hidden = !isSeat;
            codeInput.placeholder = isSeat ? "Ex.: RIO" : "Opcional";
        }

        /**
         * Confere a faixa digitada contra as outras da lista e, se a página der
         * `box.findConflict`, contra as que ela conhece fora da lista.
         * @returns {[string, HTMLInputElement]|null} Mensagem e campo a corrigir.
         */
        function findProblem() {
            const range = typed();
            if (range.scope === "waiting" && !range.code) return ["Informe o prefixo da sede.", codeInput];
            if (!/^[0-9]+$/.test(range.first)) return ["Informe a primeira etiqueta só com números.", firstInput];
            if (!/^[0-9]+$/.test(range.last)) return ["Informe a última etiqueta só com números.", lastInput];
            if (Number(range.last) > MAX_NUMBER) return ["O número é grande demais para etiqueta.", lastInput];
            if (Number(range.first) > Number(range.last)) return ["A última etiqueta vem antes da primeira.", lastInput];
            const repeated = readRanges(box).find((other) => other.row !== editor.current() && conflicts(range, other));
            if (repeated) return [`Há números repetidos na faixa ${describe(repeated)}.`, firstInput];
            const conflict = box.findConflict?.(range);
            return conflict ? [conflict, firstInput] : null;
        }

        /** Acrescenta a faixa digitada à lista; devolve false se ela for recusada. */
        function add() {
            const problem = findProblem();
            error.textContent = problem ? problem[0] : "";
            if (problem) {
                problem[1].focus();
                return false;
            }
            const { scope, event, code, first, last } = typed();
            const row = document.createElement("tr");
            row.dataset.faixa = "";
            const names = [scopeSelect.selectedOptions[0].text];
            if (event) names.push(eventSelect.selectedOptions[0].text);
            const permission = row.insertCell();
            permission.append(names.join(" · "), hiddenInput("label_scopes", scope));
            if (eventSelect) permission.append(hiddenInput("label_event_ids", event));
            for (const [value, name] of [[code, "acronyms"], [first, "initial_numbers"], [last, "final_numbers"]]) {
                row.insertCell().append(value || "—", hiddenInput(`label_${name}`, value));
            }
            const quantity = row.insertCell();
            quantity.className = "etiquetas-quantidade";
            quantity.textContent = Number(last) - Number(first) + 1;
            const edit = window.EditableList.editButton("Editar faixa");
            edit.setAttribute("aria-label", `Editar faixa ${code}${first}`);
            const remove = document.createElement("button");
            Object.assign(remove, { type: "button", className: "botao-linha icone-remover teste-remover", title: "Remover faixa" });
            remove.setAttribute("aria-label", `Remover faixa ${code}${first}`);
            row.insertCell().append(edit, " ", remove);
            editor.place(row, body);
            // A permissão e o prefixo ficam: as faixas seguintes costumam ser deles.
            firstInput.value = "";
            lastInput.value = "";
            refresh();
            firstInput.focus();
            return true;
        }

        /** Mostra ou esconde a linha "Nenhuma faixa" e atualiza a prévia. */
        function refresh() {
            body.querySelector(".teste-emissoes-vazio").hidden = readRanges(box).length > 0;
            onChange();
        }

        /** Esvazia os números; a permissão e o prefixo ficam. */
        function clearNumbers() {
            firstInput.value = "";
            lastInput.value = "";
            error.textContent = "";
            onChange();
        }

        const editor = window.EditableList.setup({
            list: body,
            itemSelector: "tr[data-faixa]",
            getEntry: () => box.querySelector(".etiquetas-entrada"),
            getAddButton: (entry) => entry.querySelector(".etiquetas-adicionar"),
            fill(row) {
                const { scope, event, code, first, last } = readRow(row);
                scopeSelect.value = scope;
                if (eventSelect) eventSelect.value = event;
                syncScope();
                [codeInput.value, firstInput.value, lastInput.value] = [code, first, last];
                error.textContent = "";
                onChange();
                firstInput.focus();
            },
            clear: clearNumbers,
        });

        /**
         * Limita as permissões oferecidas. As linhas das outras saem da lista e do
         * envio, e voltam se a permissão voltar.
         * @param {string[]} allowed Chaves de BATCH_SCOPES.
         */
        box.setScopes = (allowed) => {
            for (const option of scopeSelect.options) {
                option.hidden = option.disabled = !allowed.includes(option.value);
            }
            if (scopeSelect.selectedOptions[0]?.disabled ?? true) scopeSelect.value = allowed[0];
            for (const row of body.querySelectorAll("tr[data-faixa]")) {
                row.hidden = !allowed.includes(readRow(row).scope);
                for (const input of row.querySelectorAll("input")) input.disabled = row.hidden;
            }
            syncScope();
            refresh();
        };

        box.querySelector(".etiquetas-adicionar").addEventListener("click", add);
        scopeSelect.addEventListener("change", () => {
            syncScope();
            error.textContent = "";
            onChange();
        });
        box.addEventListener("mostrar-permissao", ({ detail }) => {
            scopeSelect.value = detail;
            syncScope();
            onChange();
        });
        for (const input of inputs) {
            input.addEventListener("keydown", (event) => {
                if (event.key !== "Enter") return;
                event.preventDefault();
                add();
            });
            input.addEventListener("input", onChange);
        }
        body.addEventListener("click", (event) => {
            const button = event.target.closest(".teste-remover");
            if (!button) return;
            button.closest("tr").remove();
            error.textContent = "";
            refresh();
            firstInput.focus();
        });

        syncScope();
        return {
            add,
            scope: () => scopeSelect.value,
            hasRanges: (scope) => readRanges(box).some((range) => range.scope === scope),
            isPending: () => Boolean(firstInput.value.trim() || lastInput.value.trim()),
            sample(scope) {
                const range = readRanges(box).find((item) => item.scope === scope);
                // Em edição, a prévia acompanha o que é digitado.
                return range && range.row !== editor.current() ? range : typed();
            },
        };
    }

    // =========================================================================
    // 2. Aparência
    // =========================================================================

    /**
     * Prepara a escolha da aparência de um bloco.
     * @param {HTMLElement} box Elemento .etiquetas-aparencia.
     * @param {() => {code: string, first: string}} getSample Etiqueta mostrada na prévia.
     * @returns {{refresh: () => void}} `refresh` refaz a prévia.
     */
    function setupIdentity(box, getSample) {
        const identityInput = box.querySelector('input[type="hidden"]');
        const models = Array.from(box.querySelectorAll('.etiquetas-modelos input[type="radio"]'));
        const panels = Array.from(box.querySelectorAll(".etiquetas-painel"));
        const fileInput = box.querySelector('input[type="file"]');
        const colorInput = box.querySelector(".etiquetas-cor");
        const textInput = box.querySelector(".etiquetas-texto");
        const numberSize = box.querySelector(".etiquetas-numero-tamanho");
        const numberColor = box.querySelector(".etiquetas-numero-cor");
        const numberValue = box.querySelector(".etiquetas-numero-valor");
        const fileName = box.querySelector(".etiquetas-arquivo-nome");
        const preview = box.querySelector(".etiquetas-previa-desenho");
        const previewHint = box.querySelector(".etiquetas-previa-dica");
        const previewError = box.querySelector(".etiquetas-previa-erro");
        const hasSavedImage = box.dataset.temImagem === "true";
        /** Centro do número na arte enviada, em % dela. */
        const position = { x: 50, y: 50 };
        /** Desenho do arquivo: guardado para não reenviar o arquivo a cada ajuste. */
        let imageDrawing = hasSavedImage ? preview.querySelector("svg") : null;
        let timer = 0;
        let request = null;

        const currentModel = () => models.find((input) => input.checked).value;
        const isImage = () => currentModel() === "image";

        /** Monta a escolha no formato de LabelIdentity. */
        function readIdentity() {
            const model = currentModel();
            if (model === "generic") return { source: "generic" };
            if (model === "image") {
                const number = { ...position, size: Number(numberSize.value), color: numberColor.value };
                return { source: "image", number };
            }
            const design = { model, color: colorInput.value, text: textInput.value.trim() };
            return { source: "design", design };
        }

        /**
         * Preenche os controles com a escolha devolvida pelo servidor.
         * @param {object} identity Escolha no formato de LabelIdentity.
         */
        function writeIdentity({ source, number, design }) {
            const model = source === "design" ? design.model : source;
            for (const input of models) input.checked = input.value === model;
            if (source === "design") {
                colorInput.value = design.color.toLowerCase();
                textInput.value = design.text;
            } else if (source === "image") {
                position.x = number.x;
                position.y = number.y;
                numberSize.value = number.size;
                numberColor.value = number.color.toLowerCase();
            }
        }

        /** Move, redimensiona e colore o número na arte enviada. */
        function placeNumber() {
            const drawing = preview.querySelector("svg");
            if (!drawing || !isImage()) return;
            const { width, height } = drawing.viewBox.baseVal;
            const text = drawing.querySelector("[data-numero]");
            text.setAttribute("x", (position.x * width) / 100);
            text.setAttribute("y", (position.y * height) / 100);
            text.setAttribute("font-size", (Number(numberSize.value) * height) / 100);
            text.setAttribute("fill", numberColor.value);
        }

        /**
         * Muda o lugar do número, sem sair da etiqueta.
         * @param {number} x Centro, em % da largura.
         * @param {number} y Centro, em % da altura.
         */
        function moveNumber(x, y) {
            position.x = Math.min(100, Math.max(0, x));
            position.y = Math.min(100, Math.max(0, y));
            store();
        }

        /** Guarda a escolha no campo enviado e ajusta o número na prévia. */
        function store() {
            identityInput.value = JSON.stringify(readIdentity());
            placeNumber();
        }

        /** @returns {{code: string, number: string}} Etiqueta da prévia; 00001 sem faixa. */
        function sampleLabel() {
            const { code, first } = getSample();
            const value = /^[0-9]+$/.test(first || "") ? first : "1";
            return { code: code || "", number: value.padStart(5, "0") };
        }

        /**
         * Pede ao servidor o desenho da escolha atual.
         * @param {File|null} file Arquivo escolhido, quando a origem é ele.
         */
        async function fetchPreview(file) {
            request?.abort();
            const controller = new AbortController();
            request = controller;
            const data = new FormData();
            const label = sampleLabel();
            data.append("identity", identityInput.value);
            data.append("code", label.code);
            data.append("number", label.number);
            data.append("is_forbidden", box.dataset.proibida);
            if (file) data.append("image", file);
            let problem = "Não foi possível mostrar a prévia.";
            try {
                const response = await fetch(box.dataset.previaUrl, {
                    method: "POST",
                    body: data,
                    signal: controller.signal,
                });
                if (response.ok) {
                    const page = new DOMParser().parseFromString(await response.text(), "text/html");
                    const drawing = document.adoptNode(page.querySelector("svg"));
                    preview.replaceChildren(drawing);
                    problem = "";
                    if (file) imageDrawing = drawing;
                    placeNumber();
                } else if (response.status === 400) {
                    problem = (await response.json()).detail;
                }
            } catch (error) {
                if (error.name === "AbortError") return;
            }
            previewError.textContent = problem;
            // Só a recusa do arquivo impede o envio; a prévia fora do ar, não.
            if (file && problem) {
                imageDrawing = null;
                preview.replaceChildren();
            }
        }

        /** Refaz a prévia, com uma espera curta enquanto o usuário ajusta. */
        function refresh() {
            store();
            clearTimeout(timer);
            if (!isImage()) {
                timer = setTimeout(() => fetchPreview(null), PREVIEW_DELAY);
                return;
            }
            request?.abort();
            if (imageDrawing) {
                imageDrawing.querySelector("[data-numero]").textContent = sampleLabel().number;
                preview.replaceChildren(imageDrawing);
            } else {
                preview.textContent = "Escolha o arquivo para ver a etiqueta.";
            }
            placeNumber();
        }

        /** Mostra só os campos do cartão escolhido; os escondidos não são enviados. */
        function showPanels() {
            const visible = { generic: "", image: "image" }[currentModel()] ?? "design";
            for (const panel of panels) {
                panel.hidden = panel.dataset.painel !== visible;
                panel.disabled = panel.hidden;
            }
            fileInput.required = isImage() && !hasSavedImage;
            previewHint.hidden = !isImage();
            // Só na arte enviada o número muda de lugar, com o mouse ou as setas.
            preview.classList.toggle("etiquetas-previa-marcavel", isImage());
            if (isImage()) preview.setAttribute("tabindex", "0");
            else preview.removeAttribute("tabindex");
            previewError.textContent = "";
            refresh();
        }

        /** Confere o tamanho do arquivo, somado aos das outras permissões, e o mostra. */
        function changeFile() {
            const form = box.closest("form");
            const files = Array.from(form.querySelectorAll('input[type="file"]:not(:disabled)'));
            const total = files.reduce((sum, input) => sum + (input.files[0]?.size || 0), 0);
            const isTooBig = total > Number(fileInput.dataset.maximo);
            for (const input of files) input.setCustomValidity("");
            fileInput.setCustomValidity(
                isTooBig ? "Os arquivos das etiquetas devem somar até 1 MB." : "",
            );
            fileInput.reportValidity();
            fileName.textContent = fileInput.files[0]?.name || fileName.dataset.vazio;
            fileInput.closest(".etiquetas-arquivo").classList.toggle("etiquetas-arquivo-escolhido", Boolean(fileInput.files[0]));
            imageDrawing = null;
            refresh();
            if (fileInput.files[0] && !isTooBig) fetchPreview(fileInput.files[0]);
        }

        for (const input of models) input.addEventListener("change", showPanels);
        fileInput.addEventListener("change", changeFile);
        for (const input of [colorInput, textInput]) input.addEventListener("input", refresh);
        for (const input of [numberSize, numberColor]) input.addEventListener("input", store);
        const showSize = () => { numberValue.textContent = `${numberSize.value}%`; };
        numberSize.addEventListener("input", showSize);
        preview.addEventListener("click", (event) => {
            const drawing = event.target.closest("svg");
            if (!drawing || !isImage()) return;
            const area = drawing.getBoundingClientRect();
            moveNumber(
                ((event.clientX - area.left) / area.width) * 100,
                ((event.clientY - area.top) / area.height) * 100,
            );
        });
        preview.addEventListener("keydown", (event) => {
            const step = {
                ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1],
            }[event.key];
            if (!step || !isImage()) return;
            event.preventDefault();
            moveNumber(position.x + step[0], position.y + step[1]);
        });

        let saved = null;
        try {
            saved = JSON.parse(identityInput.value);
        } catch {
            // Vazio num formulário novo.
        }
        writeIdentity(saved || { source: "generic" });
        showSize();
        showPanels();
        return { refresh };
    }

    // =========================================================================
    // 3. Blocos
    // =========================================================================

    /**
     * Mostra a aparência da permissão escolhida, se já houver faixa dela; senão, o
     * aviso. A de uma permissão sem faixa não é enviada: não há o que gravar.
     * @param {object} block Bloco com `ranges`, `identities` e `emptyNote`.
     * @returns {void}
     */
    function syncAppearance({ ranges, identities, emptyNote }) {
        if (!ranges || !emptyNote) return;
        for (const { box, scope } of identities) {
            const hasRanges = ranges.hasRanges(scope);
            box.hidden = !hasRanges || scope !== ranges.scope();
            for (const field of box.querySelectorAll('input[name$="_identity"], input[type="file"]')) {
                field.disabled = !hasRanges;
            }
        }
        emptyNote.hidden = identities.some(({ box }) => !box.hidden);
    }

    const blocks = Array.from(document.querySelectorAll(".etiquetas-bloco"), (element) => {
        const rangesBox = element.querySelector(".etiquetas-faixas");
        const emptyNote = element.querySelector(".etiquetas-aparencia-vazia");
        const block = { element, ranges: null, identities: [], emptyNote };
        if (rangesBox) {
            block.ranges = setupRanges(rangesBox, () => {
                syncAppearance(block);
                for (const { box, identity } of block.identities) {
                    if (!box.hidden) identity.refresh();
                }
            });
        }
        block.identities = Array.from(element.querySelectorAll(".etiquetas-aparencia"), (box) => {
            // Sem faixas na página (arte de um lote), a etiqueta vem dos atributos.
            const { codigo, numeroExemplo, escopos: scope } = box.dataset;
            const getSample = block.ranges
                ? () => block.ranges.sample(scope)
                : () => ({ code: codigo, first: numeroExemplo });
            // O navegador só aponta o arquivo que falta se ele estiver à mostra.
            box.addEventListener("invalid", () => {
                if (box.hidden) rangesBox.dispatchEvent(new CustomEvent("mostrar-permissao", { detail: scope }));
            }, { capture: true });
            return { box, scope, identity: setupIdentity(box, getSample) };
        });
        syncAppearance(block);
        return block;
    });

    /** Desativa os blocos que o CSS escondeu, para não serem conferidos nem enviados. */
    function syncBlocks() {
        for (const { element } of blocks) {
            element.disabled = getComputedStyle(element).display === "none";
        }
    }

    for (const form of new Set(blocks.map(({ element }) => element.closest("form")))) {
        form.addEventListener("change", syncBlocks);
        // Na captura, antes do resumo do formulário de evento: a faixa digitada e
        // não adicionada entra na lista, ou o envio para no erro dela.
        form.addEventListener("submit", (event) => {
            const isRefused = blocks.some(({ element, ranges }) => (
                element.closest("form") === form && !element.disabled && ranges?.isPending() && !ranges.add()
            ));
            if (!isRefused) return;
            event.preventDefault();
            event.stopImmediatePropagation();
        }, { capture: true });
    }
    syncBlocks();

    window.LabelFields = { readRanges, conflicts, describe };
})();
