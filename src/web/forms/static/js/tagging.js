/**
 * Formulário de teste e etiquetagem: fiscais, entidade, etiquetas e emissões de RF.
 *
 * Cada item das listas leva inputs hidden com os nomes que o servidor lê
 * (fiscal_ids, labels, frequencies, bandwidth_ids, application_type_ids). O servidor
 * desenha os itens já enviados quando o formulário volta com erro; por isso a
 * remoção usa delegação de eventos. Os textos entram por textContent, nunca como HTML.
 */
(function () {
    "use strict";

    const form = document.getElementById("formulario-teste");
    if (!form) {
        return;
    }

    // Leva o foco à mensagem de erro do servidor, quando houver.
    const serverError = document.getElementById("teste-form-erro");
    if (serverError) {
        serverError.focus();
    }

    /**
     * Cria um input hidden para ser enviado com o formulário.
     * @param {string} name Nome do campo esperado pelo servidor.
     * @param {string} value Valor do campo.
     * @returns {HTMLInputElement} Input pronto para ser anexado.
     */
    function hiddenInput(name, value) {
        const input = document.createElement("input");
        input.type = "hidden";
        input.name = name;
        input.value = value;
        return input;
    }

    /**
     * Cria o botão "x" de remover; a ação fica na delegação da lista.
     * @param {string} label Descrição lida pelo leitor de tela.
     * @returns {HTMLButtonElement} Botão de remover.
     */
    function removeButton(label) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "teste-remover";
        button.setAttribute("aria-label", label);
        button.title = label;
        button.textContent = "×";
        return button;
    }

    /**
     * Cria um chip com texto, input hidden e botão de remover.
     * @param {string} text Texto exibido.
     * @param {string} name Nome do input hidden.
     * @param {string} value Valor enviado.
     * @returns {HTMLLIElement} Chip.
     */
    function chip(text, name, value) {
        const item = document.createElement("li");
        const span = document.createElement("span");
        span.textContent = text;
        item.append(span, hiddenInput(name, value), removeButton("Remover " + text));
        return item;
    }

    /**
     * Chama onRemove(item) quando o "x" de um item da lista é clicado.
     * @param {HTMLElement} list Lista (ul ou tbody).
     * @param {string} itemSelector Seletor do item a remover.
     * @param {Function} onRemove Recebe o item, já fora da lista.
     */
    function onRemoveClick(list, itemSelector, onRemove) {
        list.addEventListener("click", function (event) {
            const button = event.target.closest(".teste-remover");
            if (!button) {
                return;
            }
            const item = button.closest(itemSelector);
            item.remove();
            onRemove(item);
        });
    }

    /**
     * Faz o Enter de um campo acionar o botão de adicionar, em vez de enviar o formulário.
     * @param {HTMLElement[]} inputs Campos que alimentam a lista.
     * @param {Function} add Função de adicionar.
     */
    function addOnEnter(inputs, add) {
        inputs.forEach(function (input) {
            input.addEventListener("keydown", function (event) {
                if (event.key === "Enter") {
                    event.preventDefault();
                    add();
                }
            });
        });
    }

    /**
     * Remove acentos, caixa e espaços das pontas para comparar textos.
     * @param {string} text Texto digitado ou cadastrado.
     * @returns {string} Texto normalizado.
     */
    function normalize(text) {
        return text.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase().trim();
    }

    // --- Fiscais ---
    // O nome vem das sugestões da equipe (datalist) e vira uma linha da lista,
    // no mesmo desenho da "Equipe envolvida" do evento.
    const fiscalInput = document.getElementById("fiscal-nome");
    if (fiscalInput) {
        const fiscalOptions = document.getElementById("fiscais-equipe");
        const fiscalList = document.getElementById("fiscais-lista");
        const fiscalError = document.getElementById("fiscal-erro");
        const fiscalTotal = document.getElementById("fiscais-total");
        const fiscalEmpty = document.getElementById("fiscais-vazio");

        /** Atualiza o total "(N)" e a mensagem de lista vazia. */
        const refreshFiscais = function () {
            const total = fiscalList.querySelectorAll("li").length;
            fiscalTotal.textContent = total ? "(" + total + ")" : "";
            fiscalEmpty.hidden = total > 0;
        };

        const addFiscal = function () {
            const typed = normalize(fiscalInput.value);
            if (!typed) {
                fiscalInput.focus();
                return;
            }
            const option = Array.from(fiscalOptions.options).find(function (item) {
                return normalize(item.value) === typed;
            });
            if (!option) {
                const chosen = Array.from(fiscalList.querySelectorAll("li")).some(function (item) {
                    return normalize(item.dataset.nome) === typed;
                });
                fiscalError.textContent = chosen
                    ? "Este fiscal já está no teste."
                    : "Escolha um fiscal da equipe do evento.";
                return;
            }
            fiscalError.textContent = "";
            const item = document.createElement("li");
            item.className = "fiscal-linha";
            item.dataset.nome = option.value;
            const name = document.createElement("span");
            name.textContent = option.value;
            const remove = removeButton("Remover " + option.value);
            remove.classList.add("btn", "btn-secondary", "fiscal-remover");
            item.append(name, hiddenInput("fiscal_ids", option.dataset.id), remove);
            fiscalList.append(item);
            option.remove();
            refreshFiscais();
            fiscalInput.value = "";
            fiscalInput.focus();
        };

        // O fiscal removido volta às sugestões.
        onRemoveClick(fiscalList, "li", function (item) {
            const option = document.createElement("option");
            option.value = item.dataset.nome;
            option.dataset.id = item.querySelector("input").value;
            fiscalOptions.append(option);
            refreshFiscais();
            fiscalInput.focus();
        });

        document.getElementById("fiscal-adicionar").addEventListener("click", addFiscal);
        addOnEnter([fiscalInput], addFiscal);
        fiscalInput.addEventListener("input", function () { fiscalError.textContent = ""; });
    }

    // --- Entidade ---
    // A busca reaproveita uma entidade cadastrada: o ID vai em entity_id e os
    // campos ficam desabilitados (não são enviados). "Cadastrar outra" libera os campos.
    const entitySearch = document.getElementById("entidade-busca");
    const entityResults = document.getElementById("entidade-resultados");
    const entityStatus = document.getElementById("entidade-status");
    const entityId = document.getElementById("entidade-id");
    const entityFields = document.getElementById("entidade-campos");
    const entityChosen = document.getElementById("entidade-escolhida");
    const entityChosenName = document.getElementById("entidade-escolhida-nome");
    const entityInputs = {
        name: document.getElementById("entidade-nome"),
        document: document.getElementById("entidade-documento"),
        contact: document.getElementById("entidade-responsavel"),
        phone: document.getElementById("entidade-telefone"),
        email: document.getElementById("entidade-email"),
    };
    let searchTimer = null;
    let searchRequest = null;

    /**
     * Preenche os campos com uma entidade, ou limpa tudo com null.
     * @param {Object|null} entity Entidade da busca, ou null para cadastrar outra.
     */
    function setEntity(entity) {
        entityId.value = entity ? entity.id : "";
        Object.keys(entityInputs).forEach(function (key) {
            entityInputs[key].value = entity ? entity[key] : "";
        });
        entityFields.querySelectorAll('input[name="entity_profile"]').forEach(function (radio) {
            radio.checked = Boolean(entity) && radio.value === entity.profile;
        });
        // Campo desabilitado não é enviado: o servidor usa só o entity_id.
        entityFields.querySelectorAll("input").forEach(function (input) {
            input.disabled = Boolean(entity);
        });
        entityChosen.hidden = !entity;
        entityChosenName.textContent = entity ? entity.name : "";
        entityResults.replaceChildren();
        entitySearch.value = "";
        entityStatus.textContent = entity ? "" : "Preencha os dados da nova entidade.";
        if (!entity) {
            entityInputs.name.focus();
        }
    }

    /**
     * Mostra as entidades encontradas, cada uma com o botão de usar.
     * @param {Object[]} entities Resultado de lookup_entities.
     */
    function showEntities(entities) {
        entityResults.replaceChildren();
        entityStatus.textContent = entities.length ? "" : "Nenhuma entidade encontrada. Preencha os dados abaixo.";
        entities.forEach(function (entity) {
            const item = document.createElement("li");
            item.className = "fiscal-linha";
            const text = document.createElement("span");
            text.textContent = entity.name + (entity.document ? " — " + entity.document : "");
            const use = document.createElement("button");
            use.type = "button";
            use.className = "btn btn-secondary fiscal-adicionar";
            use.textContent = "+";
            use.setAttribute("aria-label", "Usar " + entity.name);
            use.title = "Usar " + entity.name;
            use.addEventListener("click", function () { setEntity(entity); });
            item.append(text, use);
            entityResults.append(item);
        });
    }

    /** Consulta o servidor 300 ms depois da última tecla, cancelando a anterior. */
    function searchEntities() {
        clearTimeout(searchTimer);
        const term = entitySearch.value.trim();
        if (term.length < 2) {
            entityResults.replaceChildren();
            entityStatus.textContent = "";
            return;
        }
        searchTimer = setTimeout(function () {
            if (searchRequest) {
                searchRequest.abort();
            }
            searchRequest = new AbortController();
            const url = entitySearch.dataset.url + "?q=" + encodeURIComponent(term);
            fetch(url, { signal: searchRequest.signal, headers: { Accept: "application/json" } })
                .then(function (response) {
                    if (!response.ok) {
                        throw new Error(String(response.status));
                    }
                    return response.json();
                })
                .then(showEntities)
                .catch(function (error) {
                    if (error.name !== "AbortError") {
                        entityStatus.textContent = "Não foi possível buscar as entidades. Tente novamente.";
                    }
                });
        }, 300);
    }

    entitySearch.addEventListener("input", searchEntities);
    entitySearch.addEventListener("keydown", function (event) {
        if (event.key === "Escape") {
            entityResults.replaceChildren();
        } else if (event.key === "Enter") {
            // Enter usa o primeiro resultado em vez de enviar o formulário.
            event.preventDefault();
            const first = entityResults.querySelector("button");
            if (first) {
                first.click();
            }
        }
    });
    // Fecha a lista quando o foco sai da busca e dos resultados.
    entitySearch.parentElement.addEventListener("focusout", function (event) {
        if (!entitySearch.parentElement.contains(event.relatedTarget)) {
            entityResults.replaceChildren();
        }
    });
    document.getElementById("entidade-limpar").addEventListener("click", function () {
        setEntity(null);
    });

    // --- Etiquetas ---
    const labelInput = document.getElementById("etiqueta-numero");
    const labelList = document.getElementById("etiquetas-lista");

    function addLabel() {
        const value = labelInput.value.trim();
        if (!value) {
            labelInput.focus();
            return;
        }
        const repeated = Array.from(labelList.querySelectorAll("input")).some(function (input) {
            return input.value === value;
        });
        if (!repeated) {
            labelList.append(chip(value, "labels", value));
        }
        labelInput.value = "";
        labelInput.focus();
    }

    // Uma etiqueta por equipamento: o contador compara com a quantidade.
    const quantity = document.getElementById("quantidade-equipamento");
    const labelCounter = document.getElementById("etiquetas-contagem");
    const labelError = document.getElementById("etiqueta-erro");

    /** Mostra "N de M" e destaca quando o número de etiquetas difere da quantidade. */
    function refreshLabels() {
        const total = labelList.querySelectorAll("li").length;
        const expected = Number(quantity.value) || 0;
        labelCounter.textContent = "(" + total + " de " + expected + ")";
        labelCounter.classList.toggle("teste-contagem-alerta", total !== expected);
        if (total === expected) {
            labelError.textContent = "";
        }
    }

    document.getElementById("etiqueta-adicionar").addEventListener("click", function () {
        addLabel();
        refreshLabels();
    });
    addOnEnter([labelInput], function () {
        addLabel();
        refreshLabels();
    });
    onRemoveClick(labelList, "li", function () {
        refreshLabels();
        labelInput.focus();
    });
    quantity.addEventListener("input", refreshLabels);
    refreshLabels();

    // Confere a regra antes de enviar, para não perder a viagem ao servidor.
    form.addEventListener("submit", function (event) {
        const total = labelList.querySelectorAll("li").length;
        const expected = Number(quantity.value) || 0;
        if (expected > 0 && total !== expected) {
            event.preventDefault();
            labelCounter.classList.add("teste-contagem-alerta");
            labelError.textContent = "Informe " + expected + (expected === 1 ? " etiqueta" : " etiquetas")
                + ", uma por equipamento. Há " + total + " na lista.";
            labelInput.focus();
        }
    });

    // --- Emissões de RF ---
    const frequency = document.getElementById("emissao-frequencia");
    const bandwidth = document.getElementById("emissao-largura");
    const applicationType = document.getElementById("emissao-tipo-aplicacao");
    const emissionList = document.getElementById("emissoes-lista");
    const emptyRow = emissionList.querySelector(".teste-emissoes-vazio");
    const counter = document.getElementById("emissoes-contagem");
    const emissionError = document.getElementById("emissao-erro");

    /** Atualiza o contador e a linha "Nenhuma emissão". */
    function refreshEmissions() {
        const total = emissionList.querySelectorAll("tr[data-emissao]").length;
        counter.textContent = total + (total === 1 ? " emissão" : " emissões");
        emptyRow.hidden = total > 0;
    }

    /**
     * Confere um campo numérico positivo da emissão.
     * @param {HTMLInputElement} input Campo a conferir.
     * @param {string} name Nome usado na mensagem.
     * @returns {string} Mensagem de erro, ou vazio se o valor for válido.
     */
    function numberError(input, name) {
        if (!input.value || !input.checkValidity() || Number(input.value) <= 0) {
            return "Informe " + name + " maior que zero, com até 3 casas decimais.";
        }
        return "";
    }

    /**
     * Texto da opção escolhida num select.
     * @param {HTMLSelectElement} select Campo da emissão.
     * @returns {string} Texto exibido na tabela.
     */
    function selectedText(select) {
        return select.options[select.selectedIndex].text;
    }

    function addEmission() {
        const error = numberError(frequency, "a frequência")
            || (bandwidth.value ? "" : "Selecione a largura de banda.")
            || (applicationType.value ? "" : "Selecione o tipo de aplicação.");
        emissionError.textContent = error;
        if (error) {
            return;
        }
        // Cada célula: texto exibido, nome do input hidden e valor enviado.
        const cells = [
            [frequency.value, "frequencies", frequency.value],
            [selectedText(bandwidth), "bandwidth_ids", bandwidth.value],
            [selectedText(applicationType), "application_type_ids", applicationType.value],
        ];
        const row = document.createElement("tr");
        row.dataset.emissao = "";
        cells.forEach(function (values) {
            const cell = document.createElement("td");
            cell.textContent = values[0];
            cell.append(hiddenInput(values[1], values[2]));
            row.append(cell);
        });
        const actions = document.createElement("td");
        actions.append(removeButton("Remover emissão " + frequency.value + " MHz"));
        row.append(actions);
        emissionList.append(row);
        refreshEmissions();

        // O tipo de aplicação costuma se repetir; frequência e largura mudam a cada linha.
        frequency.value = "";
        bandwidth.value = "";
        frequency.focus();
    }

    document.getElementById("emissao-adicionar").addEventListener("click", addEmission);
    addOnEnter([frequency, bandwidth, applicationType], addEmission);
    onRemoveClick(emissionList, "tr", refreshEmissions);
    refreshEmissions();
})();
