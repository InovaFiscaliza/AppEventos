/**
 * Formulário de teste e etiquetagem: fiscais, entidade, responsáveis, etiquetas,
 * homologação, tipo de equipamento "Outros" e emissões de RF.
 *
 * Cada item das listas leva inputs hidden com os nomes que o servidor lê
 * (fiscal_ids, responsible_*, labels, frequencies, bandwidths,
 * application_type_ids). O servidor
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
    // Mesmo formato da "Equipe envolvida" do evento: a busca lista, abaixo do campo,
    // os fiscais da equipe do evento que ainda não estão no teste, cada um com "+".
    // Os escolhidos viram linhas da lista ao lado, com input hidden "fiscal_ids".
    const fiscalInput = document.getElementById("fiscal-nome");
    if (fiscalInput) {
        const MAX_FISCAL_RESULTS = 8;
        const team = Array.from(document.querySelectorAll("#fiscais-equipe > li"), function (item) {
            return { id: item.dataset.id, name: item.dataset.nome, key: normalize(item.dataset.nome) };
        });
        const fiscalResults = document.getElementById("fiscais-resultados");
        const fiscalStatus = document.getElementById("fiscal-status");
        const fiscalList = document.getElementById("fiscais-lista");
        const fiscalTotal = document.getElementById("fiscais-total");
        const fiscalEmpty = document.getElementById("fiscais-vazio");

        /** @returns {Set<string>} IDs dos fiscais já no teste. */
        const chosenIds = function () {
            return new Set(Array.from(fiscalList.querySelectorAll('input[name="fiscal_ids"]'), function (input) {
                return input.value;
            }));
        };

        /** Atualiza o total "(N)" e a mensagem de lista vazia. */
        const refreshFiscais = function () {
            const total = fiscalList.querySelectorAll("li").length;
            fiscalTotal.textContent = total ? "(" + total + ")" : "";
            fiscalEmpty.hidden = total > 0;
        };

        /**
         * Cria a linha de um fiscal com o botão de incluir ou remover.
         * @param {string} name Nome exibido.
         * @param {string} text Texto do botão ("+" ou "×").
         * @param {string} label Rótulo acessível do botão.
         * @param {string} className Classes do botão.
         * @returns {HTMLLIElement} Linha.
         */
        const fiscalRow = function (name, text, label, className) {
            const item = document.createElement("li");
            item.className = "fiscal-linha";
            item.dataset.nome = name;
            const span = document.createElement("span");
            span.textContent = name;
            const button = document.createElement("button");
            button.type = "button";
            button.className = "btn btn-secondary " + className;
            button.textContent = text;
            button.title = label;
            button.setAttribute("aria-label", label);
            item.append(span, button);
            return item;
        };

        const addFiscal = function (fiscal) {
            const item = fiscalRow(fiscal.name, "×", "Remover " + fiscal.name, "fiscal-remover teste-remover");
            item.insertBefore(hiddenInput("fiscal_ids", fiscal.id), item.lastChild);
            fiscalList.append(item);
            refreshFiscais();
            fiscalInput.value = "";
            fiscalResults.replaceChildren();
            fiscalStatus.textContent = fiscal.name + " foi adicionado ao teste.";
            fiscalInput.focus();
        };

        /** Mostra os fiscais da equipe que correspondem à busca e ainda não estão no teste. */
        const renderFiscalResults = function () {
            const term = normalize(fiscalInput.value);
            fiscalResults.replaceChildren();
            fiscalStatus.textContent = "";
            if (!term) {
                return;
            }
            const chosen = chosenIds();
            const matches = team.filter(function (fiscal) {
                return !chosen.has(fiscal.id) && fiscal.key.includes(term);
            });
            matches.slice(0, MAX_FISCAL_RESULTS).forEach(function (fiscal) {
                const row = fiscalRow(fiscal.name, "+", "Adicionar " + fiscal.name, "fiscal-adicionar");
                row.lastChild.addEventListener("click", function () { addFiscal(fiscal); });
                fiscalResults.append(row);
            });
            if (!matches.length) {
                fiscalStatus.textContent = "Nenhum fiscal da equipe do evento corresponde à busca.";
            } else if (matches.length > MAX_FISCAL_RESULTS) {
                fiscalStatus.textContent = "Exibindo " + MAX_FISCAL_RESULTS
                    + " resultados. Refine a busca para ver outros nomes.";
            }
        };

        fiscalInput.addEventListener("input", renderFiscalResults);
        fiscalInput.addEventListener("keydown", function (event) {
            if (event.key === "Escape") {
                fiscalResults.replaceChildren();
            } else if (event.key === "Enter") {
                // Enter adiciona o primeiro resultado em vez de enviar o formulário.
                event.preventDefault();
                const first = fiscalResults.querySelector("button");
                if (first) {
                    first.click();
                }
            }
        });
        // Fecha os resultados quando o foco sai da busca e da lista.
        fiscalInput.parentElement.addEventListener("focusout", function (event) {
            if (!fiscalInput.parentElement.contains(event.relatedTarget)) {
                fiscalResults.replaceChildren();
            }
        });
        onRemoveClick(fiscalList, "li", function (item) {
            refreshFiscais();
            fiscalStatus.textContent = item.dataset.nome + " foi removido do teste.";
            fiscalInput.focus();
        });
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
        loadLinkedResponsibles(entity);
        refreshOwnResponsible();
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

    // --- Responsáveis ---
    // Quem representa a entidade no evento. Os já vinculados (data-vinculado) vêm do
    // servidor e só são exibidos; cada novo leva inputs hidden em listas paralelas.
    const responsiblePanel = document.getElementById("responsaveis");
    const responsibleList = document.getElementById("responsaveis-lista");
    const responsibleEmpty = responsibleList.querySelector(".teste-emissoes-vazio");
    const responsibleCounter = document.getElementById("responsaveis-contagem");
    const responsibleError = document.getElementById("responsavel-erro");
    const responsibleOwn = document.getElementById("responsavel-propria");
    const responsibleForeign = document.getElementById("responsavel-estrangeiro");
    const responsibleInputs = {
        name: document.getElementById("responsavel-nome"),
        document: document.getElementById("responsavel-documento"),
        phone: document.getElementById("responsavel-telefone"),
        email: document.getElementById("responsavel-email"),
    };
    let responsibleRequest = null;

    /** Atualiza o contador e a linha "Nenhum responsável". */
    function refreshResponsibles() {
        const total = responsibleList.querySelectorAll("tr[data-responsavel]").length;
        responsibleCounter.textContent = total ? "(" + total + ")" : "";
        responsibleEmpty.hidden = total > 0;
    }

    /**
     * Cria uma célula com texto e, opcionalmente, inputs hidden.
     * @param {string} text Texto exibido.
     * @param {HTMLInputElement[]} inputs Inputs enviados com o formulário.
     * @returns {HTMLTableCellElement} Célula.
     */
    function cell(text, inputs) {
        const td = document.createElement("td");
        td.textContent = text;
        td.append.apply(td, inputs || []);
        return td;
    }

    /**
     * Texto do documento na tabela, marcando o passaporte.
     * @param {string} value CPF ou passaporte.
     * @param {boolean} foreign Se é passaporte (IC_ESTRANGEIRO).
     * @returns {string} Texto exibido.
     */
    function documentText(value, foreign) {
        return value + (foreign ? " (passaporte)" : "");
    }

    /**
     * Mostra os responsáveis já vinculados à entidade escolhida, ou limpa com null.
     * @param {Object|null} entity Entidade da busca.
     */
    function loadLinkedResponsibles(entity) {
        responsibleList.querySelectorAll("tr[data-vinculado]").forEach(function (row) {
            row.remove();
        });
        refreshResponsibles();
        if (responsibleRequest) {
            responsibleRequest.abort();
        }
        if (!entity) {
            return;
        }
        responsibleRequest = new AbortController();
        const url = responsiblePanel.dataset.url + "?event_id=" + encodeURIComponent(responsiblePanel.dataset.evento)
            + "&entity_id=" + encodeURIComponent(entity.id);
        fetch(url, { signal: responsibleRequest.signal, headers: { Accept: "application/json" } })
            .then(function (response) {
                if (!response.ok) {
                    throw new Error(String(response.status));
                }
                return response.json();
            })
            .then(function (people) {
                people.forEach(function (person) {
                    const row = document.createElement("tr");
                    row.dataset.responsavel = "";
                    row.dataset.vinculado = "";
                    row.append(
                        cell(person.name),
                        cell(documentText(person.document, person.foreign)),
                        cell(person.email),
                        cell(person.phone),
                        cell("já vinculado"),
                    );
                    responsibleEmpty.after(row);
                });
                refreshResponsibles();
            })
            .catch(function (error) {
                if (error.name !== "AbortError") {
                    responsibleError.textContent = "Não foi possível buscar os responsáveis da entidade.";
                }
            });
    }

    // Rótulo do documento da entidade conforme o perfil marcado.
    const entityDocumentLabel = document.getElementById("entidade-documento-rotulo");
    const ENTITY_DOCUMENT_LABELS = {
        PF: "CPF",
        PJ: "CNPJ",
        ESTRANGEIRO: "Passaporte ou documento estrangeiro",
    };

    /**
     * Ajusta o painel ao perfil da entidade: o rótulo do documento e o botão
     * "O responsável é a própria entidade", que só existe para pessoa física
     * (nova ou já cadastrada).
     */
    function refreshOwnResponsible() {
        const profile = entityFields.querySelector('input[name="entity_profile"]:checked');
        const code = profile ? profile.value : "";
        entityDocumentLabel.textContent = ENTITY_DOCUMENT_LABELS[code] || "Documento";
        responsibleOwn.hidden = code !== "PF";
    }

    /** A dica do campo acompanha a caixa "Passaporte". */
    function refreshDocumentHint() {
        responsibleInputs.document.placeholder = responsibleForeign.checked
            ? "Número do passaporte"
            : "CPF, só números";
    }

    function addResponsible() {
        const name = responsibleInputs.name.value.trim();
        const documentValue = responsibleInputs.document.value.trim();
        const error = (name ? "" : "Informe o nome do responsável.")
            || (documentValue ? "" : responsibleForeign.checked
                ? "Informe o passaporte do responsável."
                : "Informe o CPF do responsável.");
        responsibleError.textContent = error;
        if (error) {
            return;
        }
        const foreign = responsibleForeign.checked ? "1" : "0";
        const phone = responsibleInputs.phone.value.trim();
        const email = responsibleInputs.email.value.trim();
        const row = document.createElement("tr");
        row.dataset.responsavel = "";
        const actions = document.createElement("td");
        actions.append(removeButton("Remover responsável " + name));
        row.append(
            cell(name, [hiddenInput("responsible_names", name)]),
            cell(documentText(documentValue, foreign === "1"), [
                hiddenInput("responsible_documents", documentValue),
                hiddenInput("responsible_foreign", foreign),
            ]),
            cell(email, [hiddenInput("responsible_emails", email)]),
            cell(phone, [hiddenInput("responsible_phones", phone)]),
            actions,
        );
        responsibleList.append(row);
        Object.keys(responsibleInputs).forEach(function (key) {
            responsibleInputs[key].value = "";
        });
        responsibleForeign.checked = false;
        refreshDocumentHint();
        refreshResponsibles();
        responsibleInputs.name.focus();
    }

    // O botão só aparece para pessoa física: o documento da entidade é um CPF.
    responsibleOwn.addEventListener("click", function () {
        responsibleInputs.name.value = entityInputs.name.value;
        responsibleInputs.document.value = entityInputs.document.value;
        responsibleForeign.checked = false;
        refreshDocumentHint();
        responsibleInputs.email.focus();
    });
    entityFields.addEventListener("change", refreshOwnResponsible);
    responsibleForeign.addEventListener("change", refreshDocumentHint);
    document.getElementById("responsavel-adicionar").addEventListener("click", addResponsible);
    addOnEnter(Object.values(responsibleInputs), addResponsible);
    onRemoveClick(responsibleList, "tr", refreshResponsibles);
    refreshResponsibles();
    refreshOwnResponsible();

    // --- Etiquetas ---
    // Cadastradas por faixa: a primeira, como impressa, e quantas seguem dela. Cada
    // faixa vira um chip com um input hidden "labels" por etiqueta, mantendo os
    // zeros à esquerda da primeira (00009 + 3 = 00009, 00010, 00011). Várias
    // faixas podem somar a quantidade de equipamentos (ex.: 00001 + 10 e 00031 + 10).
    const labelInput = document.getElementById("etiqueta-numero");
    const labelCount = document.getElementById("etiqueta-quantidade");
    const labelList = document.getElementById("etiquetas-lista");
    const quantity = document.getElementById("quantidade-equipamento");
    const labelCounter = document.getElementById("etiquetas-contagem");
    const labelError = document.getElementById("etiqueta-erro");
    const labelRangeHint = document.getElementById("etiqueta-faixa");
    const permissionRadios = Array.from(form.querySelectorAll('input[name="permission"]'));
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
        const outside = Array.from(labelList.querySelectorAll('input[name="labels"]'), function (input) {
            return input.value;
        }).filter(function (code) { return !inRanges(ranges, Number(code)); });
        labelError.textContent = outside.length
            ? "Fora da faixa desta permissão: " + outside.slice(0, 5).join(", ")
                + (outside.length > 5 ? "…" : "") + ". Remova essas etiquetas ou troque a permissão."
            : "";
    }

    /** @returns {number} Etiquetas já na lista. */
    function labelTotal() {
        return labelList.querySelectorAll('input[name="labels"]').length;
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
        const missing = expectedLabels() - labelTotal();
        if (expectedLabels() > 0 && count > missing) {
            return missing > 0
                ? "Faltam só " + missing + (missing === 1 ? " etiqueta" : " etiquetas")
                    + " para os " + expectedLabels() + " equipamentos."
                : "Já há uma etiqueta para cada equipamento.";
        }
        const used = new Set(Array.from(labelList.querySelectorAll('input[name="labels"]'), function (input) {
            return Number(input.value);
        }));
        const repeated = labelRange(first, count).find(function (code) {
            return used.has(Number(code));
        });
        return repeated ? "A etiqueta " + repeated + " já está na lista." : "";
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
            item.append(hiddenInput("labels", code));
        });
        item.append(removeButton("Remover etiquetas " + text));
        labelList.append(item);
        labelInput.value = "";
        labelCountTyped = false;
        refreshLabels();
        checkUsedLabels(item);
        labelInput.focus();
    }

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
     * @param {HTMLLIElement} item Chip da faixa, com os inputs hidden "labels".
     */
    function checkUsedLabels(item) {
        const codes = Array.from(item.querySelectorAll('input[name="labels"]'), function (input) {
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
    }

    document.getElementById("etiqueta-adicionar").addEventListener("click", addLabels);
    addOnEnter([labelInput, labelCount], addLabels);
    labelCount.addEventListener("input", function () {
        labelCountTyped = labelCount.value !== "";
    });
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
    // Faixas que o servidor já desenhou (edição ou formulário devolvido com erro).
    if (!form.classList.contains("form-somente-leitura")) {
        labelList.querySelectorAll("li").forEach(checkUsedLabels);
    }

    // Confere as regras antes de enviar, para não perder a viagem ao servidor.
    form.addEventListener("submit", function (event) {
        if (!responsibleList.querySelector("tr[data-responsavel]")) {
            event.preventDefault();
            responsibleError.textContent = "Informe ao menos um responsável pela entidade.";
            responsibleInputs.name.focus();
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

    // --- Homologação ---
    // Com "Sim", aparece o campo do número, que é obrigatório. O número é
    // repetido numa linha fixa no topo das observações: o textarea não a
    // contém, então ela só muda pelo campo do número.
    const approvalField = document.getElementById("homologacao-campo");
    const approvalInput = document.getElementById("homologacao-numero");
    const approvalLine = document.getElementById("observacao-homologacao");
    const approvalLineNumber = document.getElementById("observacao-homologacao-numero");
    const approvalRadios = Array.from(form.querySelectorAll('input[name="type_approved"]'));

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

    // --- Tipo de equipamento "Outros" ---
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

    // --- Emissões de RF ---
    const frequency = document.getElementById("emissao-frequencia");
    const bandwidth = document.getElementById("emissao-largura");
    const applicationType = document.getElementById("emissao-tipo-aplicacao");
    const emissionList = document.getElementById("emissoes-lista");
    const emptyRow = emissionList.querySelector(".teste-emissoes-vazio");
    const counter = document.getElementById("emissoes-contagem");
    const emissionError = document.getElementById("emissao-erro");

    // Emissões dos outros testes do evento, para o aviso de sobreposição.
    const eventEmissions = JSON.parse(emissionList.closest("table").dataset.emissoesEvento || "[]");

    /**
     * Faixa ocupada por uma emissão: frequência central ± metade da largura.
     * @param {string} frequencyMhz Frequência central em MHz.
     * @param {string} bandwidthKhz Largura de banda em kHz.
     * @returns {number[]} Par [inicial, final] em MHz.
     */
    function occupiedRange(frequencyMhz, bandwidthKhz) {
        const center = Number(frequencyMhz);
        const half = Number(bandwidthKhz) / 2000;
        return [center - half, center + half];
    }

    /**
     * Escreve uma faixa em MHz, sem o ruído das contas com ponto flutuante.
     * @param {number[]} range Par [inicial, final] em MHz.
     * @returns {string} Texto como "2380 – 2420".
     */
    function rangeText(range) {
        return range.map(function (value) {
            return String(Number(value.toFixed(9)));
        }).join(" – ");
    }

    /**
     * Diz se duas faixas se sobrepõem; encostar na borda não conta.
     * @param {number[]} first Par [inicial, final].
     * @param {number[]} second Par [inicial, final].
     * @returns {boolean} Verdadeiro se houver sobreposição.
     */
    function overlaps(first, second) {
        return first[0] < second[1] && second[0] < first[1];
    }

    /**
     * Mostra a faixa ocupada de cada linha e avisa das sobreposições com as
     * outras linhas e com os outros testes do evento. Só avisa: o envio segue.
     */
    function refreshOverlaps() {
        const rows = Array.from(emissionList.querySelectorAll("tr[data-emissao]"));
        const ranges = rows.map(function (row) {
            return occupiedRange(
                row.querySelector('input[name="frequencies"]').value,
                row.querySelector('input[name="bandwidths"]').value
            );
        });
        rows.forEach(function (row, index) {
            const range = ranges[index];
            const conflicts = [];
            ranges.forEach(function (other, otherIndex) {
                if (otherIndex !== index && overlaps(range, other)) {
                    conflicts.push(rangeText(other) + " MHz (neste teste)");
                }
            });
            eventEmissions.forEach(function (emission) {
                const other = occupiedRange(emission.frequency, emission.bandwidth);
                if (overlaps(range, other)) {
                    conflicts.push(rangeText(other) + " MHz (teste " + emission.test_id + ")");
                }
            });
            const cell = row.querySelector(".teste-emissao-faixa");
            cell.textContent = rangeText(range);
            if (conflicts.length) {
                const warning = document.createElement("span");
                warning.className = "teste-emissao-aviso";
                warning.textContent = "Sobrepõe " + conflicts.slice(0, 3).join("; ")
                    + (conflicts.length > 3 ? " e mais " + (conflicts.length - 3) : "");
                cell.append(warning);
            }
            row.classList.toggle("teste-emissao-sobreposta", conflicts.length > 0);
        });
    }

    /** Atualiza o contador, a linha "Nenhuma emissão" e os avisos de sobreposição. */
    function refreshEmissions() {
        const total = emissionList.querySelectorAll("tr[data-emissao]").length;
        counter.textContent = total + (total === 1 ? " emissão" : " emissões");
        emptyRow.hidden = total > 0;
        refreshOverlaps();
    }

    /**
     * Confere um campo numérico positivo da emissão.
     * @param {HTMLInputElement} input Campo a conferir.
     * @param {string} name Nome usado na mensagem.
     * @returns {string} Mensagem de erro, ou vazio se o valor for válido.
     */
    function numberError(input, name) {
        if (!input.value || !input.checkValidity() || Number(input.value) <= 0) {
            return "Informe " + name + " maior que zero.";
        }
        return "";
    }

    /**
     * Lê a largura de banda digitada em kHz, com vírgula ou ponto decimal.
     * @returns {string} Valor com ponto (ex.: "12.5"), ou vazio se inválido.
     */
    function bandwidthValue() {
        const value = bandwidth.value.trim().replace(",", ".");
        return /^[0-9]+(\.[0-9]+)?$/.test(value) && Number(value) > 0 ? value : "";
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
            || (bandwidthValue() ? "" : "Informe a largura de banda em kHz, maior que zero.")
            || (applicationType.value ? "" : "Selecione o tipo de aplicação.");
        emissionError.textContent = error;
        if (error) {
            return;
        }
        // Cada célula: texto exibido, nome do input hidden e valor enviado.
        const cells = [
            [frequency.value, "frequencies", frequency.value],
            [bandwidthValue(), "bandwidths", bandwidthValue()],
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
        // A faixa ocupada entra depois da largura; refreshOverlaps a preenche.
        const rangeCell = document.createElement("td");
        rangeCell.className = "teste-emissao-faixa";
        row.children[1].after(rangeCell);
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
