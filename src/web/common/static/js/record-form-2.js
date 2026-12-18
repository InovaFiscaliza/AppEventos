/**
 * Partes comuns dos formulários de registro no evento (teste e etiquetagem,
 * emissão suspeita), na ordem da tela:
 *
 * 1. Utilidades: inputs hidden, botões de remover, buscas com lista de resultados.
 * 2. Fiscais: combobox com a equipe do evento.
 * 3. Entidade e responsáveis: busca, perfil (pessoa física é a própria
 *    responsável, com o contato no painel da entidade) e a tabela de
 *    responsáveis, com correção pelo ✎.
 * 4. Frequências emitidas: tabela com a faixa ocupada e o aviso de sobreposição.
 * 5. Anexos: escolhas somadas, conferidas contra os limites, arrastar e soltar
 *    e miniaturas (as dos novos, feitas pelo navegador; as dos gravados, pelo
 *    servidor).
 *
 * O formulário leva data-registro com o artigo e o nome do registro ("o teste",
 * "a emissão"), usados nas mensagens. A entidade é obrigatória quando o painel
 * dela (common/entity_fields.html) traz data-obrigatoria; opcional, os
 * responsáveis só são exigidos se a entidade for informada.
 *
 * Cada item das listas leva inputs hidden com os nomes que o servidor lê
 * (fiscal_ids, responsible_*, frequencies_mhz, bandwidths_khz,
 * application_type_ids). O servidor desenha os itens já enviados quando o
 * formulário volta com erro; por isso a remoção usa delegação de eventos. Os
 * textos entram por textContent, nunca como HTML.
 *
 * O JS de cada módulo (tagging-form-<n>.js, emission-form-<n>.js) é carregado
 * depois e usa as utilidades expostas em window.RecordForm.
 */
(function () {
    "use strict";

    const form = document.querySelector("form[data-registro]");
    if (!form) {
        return;
    }

    // "o teste" ou "a emissão": o artigo decide as contrações das mensagens.
    const record = form.dataset.registro;
    const feminine = record.startsWith("a ");
    const noun = record.slice(2);
    const toRecord = (feminine ? "à " : "ao ") + noun;
    const fromRecord = (feminine ? "da " : "do ") + noun;
    const inRecord = (feminine ? "na " : "no ") + noun;
    const thisRecord = (feminine ? "nesta " : "neste ") + noun;

    // Leva o foco à mensagem de erro do servidor, quando houver.
    const serverError = form.querySelector("p.form-erro");
    if (serverError) {
        serverError.focus();
    }

    // --- 1. Utilidades ---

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
     * Torna clicável o texto de cada item de uma lista de resultados: faz o
     * mesmo que o botão "+" do item. O mousedown não tira o foco da busca, para
     * a lista não fechar antes do clique.
     * @param {HTMLElement} list Lista de resultados (ul).
     */
    function pickOnItemClick(list) {
        list.addEventListener("mousedown", function (event) {
            if (event.target.closest("li")) {
                event.preventDefault();
            }
        });
        list.addEventListener("click", function (event) {
            const item = event.target.closest("li");
            const button = item && !event.target.closest("button") ? item.querySelector("button") : null;
            if (button) {
                button.click();
            }
        });
    }

    /**
     * Liga um campo de busca a uma lista de resultados: Enter usa o primeiro
     * resultado em vez de enviar o formulário; Esc e a saída do foco da busca
     * (div .equipe-busca) fecham a lista; clicar no texto do item o escolhe.
     * @param {HTMLInputElement} input Campo de busca.
     * @param {HTMLElement} results Lista de resultados.
     */
    function bindResultList(input, results) {
        const close = function () {
            results.replaceChildren();
            input.setAttribute("aria-expanded", "false");
        };
        input.addEventListener("keydown", function (event) {
            if (event.key === "Escape") {
                close();
            } else if (event.key === "Enter") {
                event.preventDefault();
                const first = results.querySelector("button");
                if (first) {
                    first.click();
                }
            }
        });
        const area = input.closest(".equipe-busca");
        area.addEventListener("focusout", function (event) {
            if (!area.contains(event.relatedTarget)) {
                close();
            }
        });
        pickOnItemClick(results);
    }

    /**
     * Busca no servidor (data-url do campo, parâmetro q) 300 ms depois da última
     * tecla, a partir de 2 caracteres, cancelando a consulta anterior.
     * @param {HTMLInputElement} input Campo de busca.
     * @param {HTMLElement} results Lista de resultados.
     * @param {HTMLElement} status Mensagem de situação da busca.
     * @param {Function} render Recebe os itens devolvidos pelo servidor.
     * @param {string} failure Mensagem exibida se a consulta falhar.
     */
    function remoteSearch(input, results, status, render, failure) {
        let timer = null;
        let request = null;
        input.addEventListener("input", function () {
            clearTimeout(timer);
            const term = input.value.trim();
            if (term.length < 2) {
                results.replaceChildren();
                status.textContent = "";
                return;
            }
            timer = setTimeout(function () {
                if (request) {
                    request.abort();
                }
                request = new AbortController();
                fetch(input.dataset.url + "?q=" + encodeURIComponent(term), {
                    signal: request.signal,
                    headers: { Accept: "application/json" },
                })
                    .then(function (response) {
                        if (!response.ok) {
                            throw new Error(String(response.status));
                        }
                        return response.json();
                    })
                    .then(function (items) {
                        render(items);
                        input.setAttribute("aria-expanded", String(results.children.length > 0));
                    })
                    .catch(function (error) {
                        if (error.name !== "AbortError") {
                            status.textContent = failure;
                        }
                    });
            }, 300);
        });
        bindResultList(input, results);
    }

    /**
     * Remove acentos, caixa e espaços das pontas para comparar textos.
     * @param {string} text Texto digitado ou cadastrado.
     * @returns {string} Texto normalizado.
     */
    function normalize(text) {
        return text.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase().trim();
    }

    // --- 2. Fiscais ---
    // Combobox: ao clicar no campo (com seta, como um select), abre abaixo dele os
    // fiscais da equipe do evento que ainda não estão no registro, cada um com "+";
    // digitar filtra. Clicar no nome também adiciona.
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

        /** @returns {Set<string>} IDs dos fiscais já no registro. */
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
            fiscalStatus.textContent = fiscal.name + " foi adicionado " + toRecord + ".";
            fiscalInput.focus();
        };

        /**
         * Mostra os fiscais da equipe que ainda não estão no registro: todos com o
         * campo vazio, ou os que correspondem ao texto digitado.
         */
        const renderFiscalResults = function () {
            const term = normalize(fiscalInput.value);
            fiscalResults.replaceChildren();
            fiscalStatus.textContent = "";
            const chosen = chosenIds();
            const matches = team.filter(function (fiscal) {
                return !chosen.has(fiscal.id) && fiscal.key.includes(term);
            });
            matches.slice(0, MAX_FISCAL_RESULTS).forEach(function (fiscal) {
                const row = fiscalRow(fiscal.name, "+", "Adicionar " + fiscal.name, "fiscal-adicionar");
                row.lastChild.addEventListener("click", function () { addFiscal(fiscal); });
                fiscalResults.append(row);
            });
            fiscalInput.setAttribute("aria-expanded", String(matches.length > 0));
            if (!matches.length) {
                fiscalStatus.textContent = term
                    ? "Nenhum fiscal da equipe do evento corresponde à busca."
                    : "Todos os fiscais da equipe do evento já estão " + inRecord + ".";
            } else if (matches.length > MAX_FISCAL_RESULTS) {
                fiscalStatus.textContent = "Exibindo " + MAX_FISCAL_RESULTS
                    + " resultados. Digite para ver outros nomes.";
            }
        };

        fiscalInput.addEventListener("input", renderFiscalResults);
        fiscalInput.addEventListener("focus", renderFiscalResults);
        // Clicar de novo reabre a lista fechada com Esc.
        fiscalInput.addEventListener("click", renderFiscalResults);
        bindResultList(fiscalInput, fiscalResults);
        onRemoveClick(fiscalList, "li", function (item) {
            refreshFiscais();
            fiscalStatus.textContent = item.dataset.nome + " foi removido " + fromRecord + ".";
            fiscalInput.focus();
        });
    }

    // --- 3. Entidade e responsáveis ---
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
    /**
     * Preenche os campos com uma entidade, ou limpa tudo com null.
     * @param {Object|null} entity Entidade da busca, ou null para cadastrar outra.
     */
    function setEntity(entity) {
        entityId.value = entity ? entity.id : "";
        Object.keys(entityInputs).forEach(function (key) {
            entityInputs[key].value = entity ? entity[key] : "";
        });
        entityFields.querySelectorAll('input[name="entity_profile_code"]').forEach(function (radio) {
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
        // O contato da pessoa física é da entidade anterior; o da nova vem dos vinculados.
        ownEmail.value = "";
        ownPhone.value = "";
        loadLinkedResponsibles(entity);
        refreshProfile();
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

    remoteSearch(
        entitySearch, entityResults, entityStatus, showEntities,
        "Não foi possível buscar as entidades. Tente novamente.",
    );
    document.getElementById("entidade-limpar").addEventListener("click", function () {
        setEntity(null);
    });

    // Responsáveis
    // Quem representa a entidade no evento. Cada linha da tabela leva inputs hidden
    // nas listas paralelas responsible_* (responsible_ids vazio = pessoa nova), no
    // formato da macro responsible_row do template. As linhas vêm do servidor, da
    // busca de pessoas, dos vinculados à entidade escolhida ou dos campos de cima.
    // O ✎ devolve a linha aos campos para corrigir; nome e contato corrigidos de
    // uma pessoa cadastrada atualizam o cadastro dela ao salvar.
    const responsiblePanel = document.getElementById("responsaveis");
    const responsibleList = document.getElementById("responsaveis-lista");
    const responsibleEmpty = responsibleList.querySelector(".teste-emissoes-vazio");
    const responsibleCounter = document.getElementById("responsaveis-contagem");
    const responsibleError = document.getElementById("responsavel-erro");
    const responsibleForeign = document.getElementById("responsavel-estrangeiro");
    const responsibleAdd = document.getElementById("responsavel-adicionar");
    const responsibleCancel = document.getElementById("responsavel-cancelar");
    const responsibleSearch = document.getElementById("responsavel-busca");
    const responsibleResults = document.getElementById("responsavel-resultados");
    const responsibleStatus = document.getElementById("responsavel-status");
    const responsibleInputs = {
        name: document.getElementById("responsavel-nome"),
        document: document.getElementById("responsavel-documento"),
        phone: document.getElementById("responsavel-telefone"),
        email: document.getElementById("responsavel-email"),
    };
    let responsibleRequest = null;
    // Linha em correção, ou null quando os campos incluem uma pessoa nova.
    let editingRow = null;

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
     * Chave para comparar documentos: CPF só com dígitos; passaporte como digitado.
     * @param {string} value Documento.
     * @param {boolean} foreign Se é passaporte.
     * @returns {string} Chave de comparação.
     */
    function documentKey(value, foreign) {
        return (foreign ? "E:" + value.trim().toUpperCase() : "C:" + value.replace(/\D/g, ""));
    }

    /**
     * Monta a linha de um responsável, igual à macro responsible_row do template.
     * @param {{id: (number|string), name: string, document: string, foreign: boolean,
     *     email: string, phone: string}} person Pessoa; id vazio se for nova.
     * @param {boolean} linked Já vinculada à entidade no evento: não se remove.
     * @returns {HTMLTableRowElement} Linha pronta para a tabela.
     */
    function responsibleRow(person, linked) {
        const row = document.createElement("tr");
        row.dataset.responsavel = "";
        if (linked) {
            row.dataset.vinculado = "";
        }
        const edit = document.createElement("button");
        edit.type = "button";
        edit.className = "teste-editar";
        edit.textContent = "✎";
        edit.title = "Editar responsável " + person.name;
        edit.setAttribute("aria-label", edit.title);
        const actions = document.createElement("td");
        actions.className = "teste-acoes-linha";
        actions.append(edit);
        if (linked) {
            const mark = document.createElement("span");
            mark.className = "teste-vinculado";
            mark.title = "Já vinculado à entidade neste evento";
            mark.textContent = "vinculado";
            actions.append(mark);
        } else {
            actions.append(removeButton("Remover responsável " + person.name));
        }
        row.append(
            cell(person.name, [
                hiddenInput("responsible_ids", person.id ? String(person.id) : ""),
                hiddenInput("responsible_names", person.name),
            ]),
            cell(documentText(person.document, person.foreign), [
                hiddenInput("responsible_document_codes", person.document),
                hiddenInput("responsible_is_foreign", person.foreign ? "1" : "0"),
            ]),
            cell(person.email, [hiddenInput("responsible_emails", person.email)]),
            cell(person.phone, [hiddenInput("responsible_phone_codes", person.phone)]),
            actions,
        );
        return row;
    }

    /**
     * Lê a pessoa de uma linha, pelos inputs hidden.
     * @param {HTMLTableRowElement} row Linha da tabela.
     * @returns {{id: string, name: string, document: string, foreign: boolean,
     *     email: string, phone: string}} Pessoa.
     */
    function rowPerson(row) {
        const value = function (name) {
            return row.querySelector('input[name="' + name + '"]').value;
        };
        return {
            id: value("responsible_ids"),
            name: value("responsible_names"),
            document: value("responsible_document_codes"),
            foreign: value("responsible_is_foreign") === "1",
            email: value("responsible_emails"),
            phone: value("responsible_phone_codes"),
        };
    }

    /** @returns {Object[]} Pessoas das linhas, menos a que está em correção. */
    function otherPeople() {
        return Array.from(responsibleList.querySelectorAll("tr[data-responsavel]"))
            .filter(function (row) { return row !== editingRow; })
            .map(rowPerson);
    }

    /** A dica do campo acompanha a caixa "Passaporte". */
    function refreshDocumentHint() {
        responsibleInputs.document.placeholder = responsibleForeign.checked
            ? "Número do passaporte"
            : "CPF, só números";
    }

    /** Limpa os campos e volta ao modo de incluir pessoa nova. */
    function resetResponsibleInputs() {
        Object.keys(responsibleInputs).forEach(function (key) {
            responsibleInputs[key].value = "";
        });
        responsibleForeign.checked = false;
        responsibleInputs.document.disabled = false;
        responsibleForeign.disabled = false;
        if (editingRow) {
            editingRow.classList.remove("teste-em-edicao");
        }
        editingRow = null;
        responsibleAdd.textContent = "Adicionar responsável";
        responsibleCancel.hidden = true;
        responsibleError.textContent = "";
        refreshDocumentHint();
    }

    /**
     * Passa uma linha para os campos de cima, para corrigir. O documento de
     * pessoa cadastrada fica travado: é o que a identifica.
     * @param {HTMLTableRowElement} row Linha a corrigir.
     */
    function editResponsible(row) {
        resetResponsibleInputs();
        const person = rowPerson(row);
        editingRow = row;
        row.classList.add("teste-em-edicao");
        responsibleInputs.name.value = person.name;
        responsibleInputs.document.value = person.document;
        responsibleInputs.email.value = person.email;
        responsibleInputs.phone.value = person.phone;
        responsibleForeign.checked = person.foreign;
        responsibleInputs.document.disabled = Boolean(person.id);
        responsibleForeign.disabled = Boolean(person.id);
        refreshDocumentHint();
        responsibleAdd.textContent = "Salvar alteração";
        responsibleCancel.hidden = false;
        responsibleInputs.name.focus();
    }

    /** Inclui a pessoa dos campos, ou grava a correção da linha em edição. */
    function saveResponsible() {
        const name = responsibleInputs.name.value.trim();
        const documentValue = responsibleInputs.document.value.trim();
        const foreign = responsibleForeign.checked;
        const key = documentKey(documentValue, foreign);
        const error = (name ? "" : "Informe o nome do responsável.")
            || (documentValue ? "" : foreign
                ? "Informe o passaporte do responsável."
                : "Informe o CPF do responsável.")
            || (otherPeople().some(function (other) {
                return documentKey(other.document, other.foreign) === key;
            }) ? "Esta pessoa já está na lista de responsáveis." : "");
        responsibleError.textContent = error;
        if (error) {
            return;
        }
        const person = {
            id: editingRow ? rowPerson(editingRow).id : "",
            name: name,
            document: documentValue,
            foreign: foreign,
            email: responsibleInputs.email.value.trim(),
            phone: responsibleInputs.phone.value.trim(),
        };
        if (editingRow) {
            editingRow.replaceWith(responsibleRow(person, editingRow.hasAttribute("data-vinculado")));
            responsibleStatus.textContent = "Alteração de " + name + " pronta; é gravada ao salvar " + record + ".";
        } else {
            responsibleList.append(responsibleRow(person, false));
            responsibleStatus.textContent = "";
        }
        editingRow = null;
        resetResponsibleInputs();
        refreshResponsibles();
        responsibleInputs.name.focus();
    }

    /**
     * Inclui na lista uma pessoa escolhida na busca.
     * @param {Object} person Pessoa no formato de responsible_json.
     */
    function chooseResponsible(person) {
        responsibleResults.replaceChildren();
        responsibleSearch.value = "";
        if (otherPeople().some(function (other) { return other.id === String(person.id); })) {
            responsibleStatus.textContent = person.name + " já está na lista de responsáveis.";
            return;
        }
        responsibleList.append(responsibleRow(person, false));
        refreshResponsibles();
        responsibleStatus.textContent = person.name + " foi adicionado. Use ✎ para corrigir os dados.";
        responsibleSearch.focus();
    }

    /**
     * Mostra as pessoas encontradas, cada uma com o botão de incluir.
     * @param {Object[]} people Resultado de search_responsibles.
     */
    function showResponsibles(people) {
        responsibleResults.replaceChildren();
        responsibleStatus.textContent = people.length
            ? ""
            : "Ninguém encontrado. Preencha os dados abaixo para incluir uma pessoa nova.";
        people.forEach(function (person) {
            const item = document.createElement("li");
            item.className = "fiscal-linha";
            const text = document.createElement("span");
            text.textContent = person.name + (person.document
                ? " — " + documentText(person.document, person.foreign)
                : "");
            const use = document.createElement("button");
            use.type = "button";
            use.className = "btn btn-secondary fiscal-adicionar";
            use.textContent = "+";
            use.title = "Adicionar " + person.name;
            use.setAttribute("aria-label", use.title);
            use.addEventListener("click", function () { chooseResponsible(person); });
            item.append(text, use);
            responsibleResults.append(item);
        });
    }

    /**
     * Mostra os responsáveis já vinculados à entidade escolhida, ou limpa com null.
     * Quem já está na lista (escolhido na busca) não é repetido.
     * @param {Object|null} entity Entidade da busca.
     */
    function loadLinkedResponsibles(entity) {
        responsibleList.querySelectorAll("tr[data-vinculado]").forEach(function (row) {
            if (row === editingRow) {
                resetResponsibleInputs();
            }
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
                const listed = new Set(otherPeople().map(function (other) { return other.id; }));
                people.forEach(function (person) {
                    if (!listed.has(String(person.id))) {
                        responsibleEmpty.after(responsibleRow(person, true));
                    }
                });
                refreshResponsibles();
                // Pessoa física já vinculada: o contato gravado preenche os campos dela.
                refreshProfile();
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

    // Contato da pessoa física, que é a própria responsável.
    const ownContact = document.getElementById("entidade-contato");
    const ownLinked = document.getElementById("entidade-contato-vinculado");
    const ownEmail = document.getElementById("entidade-email");
    const ownPhone = document.getElementById("entidade-telefone");

    /**
     * Ajusta a tela ao perfil da entidade. Rótulo do documento: CPF, CNPJ ou
     * passaporte. Pessoa física (nova ou já cadastrada): CPF obrigatório,
     * painel de responsáveis oculto e contato no painel da entidade; se ela já
     * estiver vinculada ao evento, os campos vêm com o contato gravado, que pode
     * ser corrigido. O servidor ignora as listas responsible_* de pessoa física.
     */
    function refreshProfile() {
        const profile = entityFields.querySelector('input[name="entity_profile_code"]:checked');
        const code = profile ? profile.value : "";
        const isPerson = code === "PF";
        entityDocumentLabel.textContent = ENTITY_DOCUMENT_LABELS[code] || "Documento";
        if (isPerson) {
            const mark = document.createElement("span");
            mark.className = "obrigatorio";
            mark.textContent = "*";
            entityDocumentLabel.append(" ", mark);
        }
        entityInputs.document.required = isPerson;
        responsiblePanel.hidden = isPerson;
        ownContact.hidden = !isPerson;
        const linked = isPerson ? responsibleList.querySelector("tr[data-vinculado]") : null;
        ownLinked.hidden = !linked;
        ownLinked.textContent = linked
            ? "Já vinculada a este evento. Corrija o e-mail e o telefone se tiverem mudado."
            : "";
        if (linked && !ownEmail.value && !ownPhone.value) {
            const person = rowPerson(linked);
            ownEmail.value = person.email;
            ownPhone.value = person.phone;
        }
        // Campo desabilitado não é enviado: só pessoa física manda contato próprio.
        ownEmail.disabled = !isPerson;
        ownPhone.disabled = !isPerson;
    }

    remoteSearch(
        responsibleSearch, responsibleResults, responsibleStatus, showResponsibles,
        "Não foi possível buscar as pessoas. Tente novamente.",
    );
    responsibleList.addEventListener("click", function (event) {
        const button = event.target.closest(".teste-editar");
        if (button) {
            editResponsible(button.closest("tr"));
        }
    });
    entityFields.addEventListener("change", refreshProfile);
    responsibleForeign.addEventListener("change", refreshDocumentHint);
    responsibleAdd.addEventListener("click", saveResponsible);
    responsibleCancel.addEventListener("click", resetResponsibleInputs);
    addOnEnter(Object.values(responsibleInputs), saveResponsible);
    onRemoveClick(responsibleList, "tr", function (row) {
        if (row === editingRow) {
            resetResponsibleInputs();
        }
        refreshResponsibles();
    });
    refreshResponsibles();
    refreshProfile();

    // Com a entidade opcional, os responsáveis só valem se ela for informada,
    // como no servidor: uma emissão de emissor não identificado não tem nenhum.
    const entityRequired = entityFields.closest("fieldset").hasAttribute("data-obrigatoria");

    /** @returns {boolean} Se a entidade foi escolhida ou digitada. */
    function isEntityInformed() {
        return Boolean(entityId.value || entityInputs.name.value.trim() || entityInputs.document.value.trim());
    }

    // Confere antes de enviar, para não perder a viagem ao servidor. Pessoa
    // física é a própria responsável e dispensa a lista.
    form.addEventListener("submit", function (event) {
        const profile = entityFields.querySelector('input[name="entity_profile_code"]:checked');
        const isPerson = Boolean(profile) && profile.value === "PF";
        if ((entityRequired || isEntityInformed()) && !isPerson
            && !responsibleList.querySelector("tr[data-responsavel]")) {
            event.preventDefault();
            responsibleError.textContent = "Informe ao menos um responsável pela entidade.";
            responsibleInputs.name.focus();
        }
    });

    // --- 4. Frequências emitidas ---
    // A tabela diz como chama cada linha (data-item e data-itens): "emissão" no
    // teste, "frequência" na emissão suspeita.
    const frequency = document.getElementById("emissao-frequencia");
    const bandwidth = document.getElementById("emissao-largura");
    const applicationType = document.getElementById("emissao-tipo-aplicacao");
    const emissionList = document.getElementById("emissoes-lista");
    const emptyRow = emissionList.querySelector(".teste-emissoes-vazio");
    const counter = document.getElementById("emissoes-contagem");
    const emissionError = document.getElementById("emissao-erro");

    const emissionTable = emissionList.closest("table");
    const itemName = emissionTable.dataset.item || "emissão";
    const itemsName = emissionTable.dataset.itens || "emissões";
    // Emissões dos outros testes do evento, para o aviso de sobreposição.
    const eventEmissions = JSON.parse(emissionTable.dataset.emissoesEvento || "[]");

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
                row.querySelector('input[name="frequencies_mhz"]').value,
                row.querySelector('input[name="bandwidths_khz"]').value
            );
        });
        rows.forEach(function (row, index) {
            const range = ranges[index];
            const conflicts = [];
            ranges.forEach(function (other, otherIndex) {
                if (otherIndex !== index && overlaps(range, other)) {
                    conflicts.push(rangeText(other) + " MHz (" + thisRecord + ")");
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

    /** Atualiza o contador, a linha da lista vazia e os avisos de sobreposição. */
    function refreshEmissions() {
        const total = emissionList.querySelectorAll("tr[data-emissao]").length;
        counter.textContent = total + " " + (total === 1 ? itemName : itemsName);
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

    /** Inclui a linha dos campos de cima, conferidos, na tabela. */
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
            [frequency.value, "frequencies_mhz", frequency.value],
            [bandwidthValue(), "bandwidths_khz", bandwidthValue()],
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
        actions.append(removeButton("Remover " + itemName + " " + frequency.value + " MHz"));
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

    // --- 5. Anexos ---
    // O campo de arquivo troca a seleção a cada escolha; aqui as escolhas se somam
    // em chosenFiles, devolvidas ao campo por um DataTransfer para irem no envio.
    const fileInput = document.getElementById("anexos-arquivos");
    const newList = document.getElementById("anexos-novos");
    const savedList = document.getElementById("anexos-gravados");
    const attachmentEmpty = document.getElementById("anexos-vazio");
    const attachmentCounter = document.getElementById("anexos-contagem");
    const attachmentError = document.getElementById("anexos-erro");
    const dropArea = document.getElementById("anexos-area");
    const accepted = fileInput.accept.split(",").filter(function (item) {
        return item.startsWith(".");
    });
    const maxBytes = Number(fileInput.dataset.maxBytes);
    const maxUpload = Number(fileInput.dataset.maxEnvio);
    const maxCount = Number(fileInput.dataset.maxQuantidade);
    const megabyte = 1024 * 1024;
    let chosenFiles = [];
    let canMerge = true;
    try {
        new DataTransfer();
    } catch (error) {
        canMerge = false; // Navegador antigo: vale a última escolha, sem somar.
    }

    /**
     * Escreve um tamanho em bytes como o usuário lê.
     * @param {number} size Tamanho em bytes.
     * @returns {string} Texto como "820 KB" ou "1,5 MB".
     */
    function sizeText(size) {
        if (size < megabyte) {
            return Math.max(1, Math.round(size / 1024)) + " KB";
        }
        return (size / megabyte).toFixed(1).replace(".", ",") + " MB";
    }

    /**
     * Anexos gravados que o registro mantém (sem a caixa Excluir marcada).
     * @returns {number} Quantidade.
     */
    function keptCount() {
        return savedList.querySelectorAll(
            "li[data-anexo] input[type=checkbox]:not(:checked)"
        ).length;
    }

    /**
     * Confere um arquivo novo contra os limites, contando os já aceitos.
     * @param {File} file Arquivo escolhido.
     * @param {File[]} acceptedFiles Arquivos já aceitos nesta conferência.
     * @returns {string} Motivo da recusa, ou vazio.
     */
    function fileError(file, acceptedFiles) {
        const name = file.name.toLowerCase();
        const dot = name.lastIndexOf(".");
        if (dot < 0 || !accepted.includes(name.slice(dot))) {
            return file.name + ": tipo não aceito.";
        }
        if (!file.size) {
            return file.name + ": arquivo vazio.";
        }
        if (file.size > maxBytes) {
            return file.name + ": passa de " + maxBytes / megabyte + " MB.";
        }
        if (keptCount() + acceptedFiles.length >= maxCount) {
            return file.name + ": " + record + " aceita até " + maxCount + " anexos.";
        }
        const total = acceptedFiles.reduce(function (sum, item) {
            return sum + item.size;
        }, file.size);
        if (total > maxUpload) {
            return file.name + ": passa de " + maxUpload / megabyte
                + " MB neste envio. Salve e acrescente o restante na edição.";
        }
        return "";
    }

    // Endereços temporários (blob:) das prévias dos arquivos escolhidos; liberados
    // a cada redesenho, para não prender a memória das fotos e vídeos.
    let previewUrls = [];

    /**
     * Extensão do arquivo em maiúsculas, mostrada no lugar da miniatura.
     * @param {string} name Nome do arquivo.
     * @returns {string} Texto como "PDF", ou vazio sem extensão.
     */
    function extensionText(name) {
        const dot = name.lastIndexOf(".");
        return dot < 0 ? "" : name.slice(dot + 1).toUpperCase();
    }

    /**
     * Troca uma miniatura que não abriu pela extensão do arquivo.
     * @param {HTMLImageElement|HTMLVideoElement} media Imagem ou vídeo da miniatura.
     */
    function showExtension(media) {
        const box = media.closest(".anexo-miniatura");
        if (box) {
            box.textContent = media.dataset.extensao || "";
        }
    }

    /**
     * Miniatura de um arquivo escolhido: a própria imagem, o primeiro quadro do
     * vídeo ou, nos demais tipos (e no HEIC que o navegador não abre), a extensão.
     * @param {File} file Arquivo escolhido.
     * @returns {HTMLSpanElement} Caixa da miniatura.
     */
    function previewBox(file) {
        const box = document.createElement("span");
        box.className = "anexo-miniatura";
        box.setAttribute("aria-hidden", "true");
        const extension = extensionText(file.name);
        const kind = file.type.split("/")[0] || (/^(HEIC|HEIF)$/.test(extension) ? "image" : "");
        if (kind !== "image" && kind !== "video") {
            box.textContent = extension;
            return box;
        }
        const url = URL.createObjectURL(file);
        previewUrls.push(url);
        const media = document.createElement(kind === "image" ? "img" : "video");
        media.dataset.extensao = extension;
        media.addEventListener("error", function () { showExtension(media); });
        if (kind === "image") {
            media.alt = "";
            media.src = url;
        } else {
            // Só os metadados e o quadro de 0,1 s: o vídeo não toca.
            media.muted = true;
            media.preload = "metadata";
            media.src = url + "#t=0.1";
        }
        box.append(media);
        return box;
    }

    /** Devolve chosenFiles ao campo e redesenha a lista e o contador. */
    function refreshAttachments() {
        if (canMerge) {
            const transfer = new DataTransfer();
            chosenFiles.forEach(function (file) {
                transfer.items.add(file);
            });
            fileInput.files = transfer.files;
        }
        newList.replaceChildren();
        previewUrls.forEach(URL.revokeObjectURL);
        previewUrls = [];
        chosenFiles.forEach(function (file, index) {
            const item = document.createElement("li");
            item.dataset.indice = String(index);
            const name = document.createElement("span");
            name.className = "anexo-nome";
            name.textContent = file.name;
            const size = document.createElement("span");
            size.className = "teste-anexo-dados";
            size.textContent = sizeText(file.size);
            item.append(previewBox(file), name, size);
            if (canMerge) {
                item.append(removeButton("Retirar " + file.name));
            }
            newList.append(item);
        });
        const total = keptCount() + chosenFiles.length;
        attachmentCounter.textContent = total + (total === 1 ? " anexo" : " anexos");
        attachmentEmpty.hidden = total > 0
            || savedList.querySelector("li[data-anexo]") !== null;
    }

    /**
     * Soma arquivos escolhidos ou arrastados aos já escolhidos, conferindo cada um.
     * @param {FileList} files Arquivos novos.
     */
    function addFiles(files) {
        const picked = Array.from(files);
        const base = canMerge ? chosenFiles.slice() : [];
        const errors = [];
        picked.forEach(function (file) {
            const error = fileError(file, base);
            if (error) {
                errors.push(error);
            } else {
                base.push(file);
            }
        });
        // Sem DataTransfer não há como tirar só o arquivo recusado do campo.
        chosenFiles = !canMerge && errors.length ? [] : base;
        if (!canMerge && errors.length) {
            fileInput.value = "";
        }
        attachmentError.textContent = errors.join(" ");
        refreshAttachments();
    }

    fileInput.addEventListener("change", function () {
        addFiles(fileInput.files);
    });

    /**
     * Diz se o que está sendo arrastado traz arquivos (e não, por exemplo, texto).
     * @param {DragEvent} event Evento de arrastar.
     * @returns {boolean} Verdadeiro com arquivos.
     */
    function hasFiles(event) {
        return Array.from(event.dataTransfer.types).includes("Files");
    }

    // Arrastar só faz sentido se os arquivos puderem ser devolvidos ao campo.
    if (canMerge && !form.classList.contains("form-somente-leitura")) {
        dropArea.querySelector(".teste-anexos-dica").hidden = false;
        ["dragenter", "dragover"].forEach(function (type) {
            dropArea.addEventListener(type, function (event) {
                if (hasFiles(event)) {
                    event.preventDefault();
                    event.dataTransfer.dropEffect = "copy";
                    dropArea.classList.add("teste-anexos-area-ativa");
                }
            });
        });
        dropArea.addEventListener("dragleave", function (event) {
            if (!dropArea.contains(event.relatedTarget)) {
                dropArea.classList.remove("teste-anexos-area-ativa");
            }
        });
        dropArea.addEventListener("drop", function (event) {
            event.preventDefault();
            dropArea.classList.remove("teste-anexos-area-ativa");
            addFiles(event.dataTransfer.files);
        });
        // Um arquivo solto fora da área abriria no navegador e perderia o formulário.
        ["dragover", "drop"].forEach(function (type) {
            window.addEventListener(type, function (event) {
                if (hasFiles(event) && !dropArea.contains(event.target)) {
                    event.preventDefault();
                    event.dataTransfer.dropEffect = "none";
                }
            });
        });
    }

    newList.addEventListener("click", function (event) {
        const button = event.target.closest(".teste-remover");
        if (!button) {
            return;
        }
        chosenFiles.splice(Number(button.closest("li").dataset.indice), 1);
        attachmentError.textContent = "";
        refreshAttachments();
    });

    savedList.addEventListener("change", refreshAttachments);
    // Miniatura gravada que o servidor não conseguiu gerar: fica a extensão. O
    // erro de imagem não sobe na árvore, por isso a captura; as que falharam
    // antes deste script já estão completas, sem largura.
    savedList.addEventListener("error", function (event) {
        if (event.target.matches(".anexo-miniatura > img")) {
            showExtension(event.target);
        }
    }, true);
    savedList.querySelectorAll(".anexo-miniatura > img").forEach(function (image) {
        if (image.complete && !image.naturalWidth) {
            showExtension(image);
        }
    });
    refreshAttachments();

    // Utilidades para o JS do módulo, carregado depois deste arquivo.
    window.RecordForm = {
        form: form,
        hiddenInput: hiddenInput,
        removeButton: removeButton,
        onRemoveClick: onRemoveClick,
        addOnEnter: addOnEnter,
    };
})();
