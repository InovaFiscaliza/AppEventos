/**
 * Partes comuns dos formulários de registro no evento (teste e etiquetagem,
 * emissão suspeita, incidente, UTE), na ordem da tela. A parte que o formulário
 * não tiver (a UTE só usa a entidade) é ignorada:
 *
 * 1. Utilidades: inputs hidden, botões de remover, buscas com lista de resultados.
 * 2. Fiscais: combobox com a equipe do evento.
 * 3. Entidade e responsáveis: uma etapa por vez, das entidades do evento ao
 *    cadastro de uma nova; pessoa física é a própria responsável, com o contato
 *    no painel; os demais, em cartões, com correção pelo lápis.
 * 4. Frequências emitidas: tabela com a faixa ocupada e o aviso de sobreposição.
 * 5. Anexos: escolhas somadas, conferidas contra os limites, arrastar e soltar
 *    e miniaturas (as dos novos, feitas pelo navegador; as dos gravados, pelo
 *    servidor).
 *
 * O formulário leva data-registro com o artigo e o nome do registro ("o teste",
 * "a emissão"), usados nas mensagens. A entidade é obrigatória quando o painel
 * dela (common/partials/entity_fields.html) traz data-obrigatoria; opcional, os
 * responsáveis só são exigidos se a entidade for informada.
 *
 * Cada item das listas leva inputs hidden com os nomes que o servidor lê
 * (fiscal_ids, responsible_*, frequencies_mhz, bandwidths_khz,
 * application_type_ids). O servidor desenha os itens já enviados quando o
 * formulário volta com erro; por isso a remoção usa delegação de eventos. Os
 * textos entram por textContent, nunca como HTML.
 *
 * O JS de cada módulo (tagging-form-<n>.js) é carregado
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

    // UTE do teste e da emissão (utes/partials/ute_field.html): a opção traz um texto curto;
    // a empresa por extenso e o período da escolhida aparecem abaixo do campo.
    const uteSelect = form.querySelector('select[name="ute_id"]');
    if (uteSelect) {
        const uteDetail = document.getElementById(uteSelect.id + "-detalhe");
        uteSelect.addEventListener("change", function () {
            uteDetail.textContent = uteSelect.selectedOptions[0].dataset.detalhe;
        });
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
     * Cria o botão de remover; a ação fica na delegação da lista.
     * @param {string} label Descrição lida pelo leitor de tela.
     * @returns {HTMLButtonElement} Botão de remover.
     */
    function removeButton(label) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "botao-linha icone-remover teste-remover";
        button.setAttribute("aria-label", label);
        button.title = label;
        return button;
    }

    /**
     * Chama onRemove(item) quando o remover de um item da lista é clicado.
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
     * Lê um JSON do servidor.
     * @param {string} url Endereço com os parâmetros.
     * @param {AbortSignal} [signal] Para cancelar a consulta.
     * @returns {Promise<*>} Conteúdo; rejeitada se a consulta falhar ou for cancelada.
     */
    function fetchJson(url, signal) {
        return fetch(url, { signal: signal, headers: { Accept: "application/json" } })
            .then(function (response) {
                if (!response.ok) {
                    throw new Error(String(response.status));
                }
                return response.json();
            });
    }

    /**
     * Busca no servidor (data-url do campo, parâmetro q e, com data-evento, event_id) 300 ms depois da última
     * tecla, a partir de 2 caracteres, cancelando a consulta anterior. Guarda em
     * data-termo da lista o texto a que os resultados respondem.
     * @param {HTMLInputElement} input Campo de busca.
     * @param {HTMLElement} results Lista de resultados.
     * @param {HTMLElement} status Mensagem de situação da busca.
     * @param {Function} render Recebe os itens devolvidos pelo servidor.
     * @param {string} failure Mensagem exibida se a consulta falhar.
     * @param {Function} [onEmpty] Chamada com o texto curto demais, depois de limpar a lista.
     */
    function remoteSearch(input, results, status, render, failure, onEmpty) {
        let timer = null;
        let request = null;
        input.addEventListener("input", function () {
            clearTimeout(timer);
            if (request) {
                request.abort();
            }
            const term = input.value.trim();
            if (term.length < 2) {
                results.replaceChildren();
                results.dataset.termo = "";
                status.textContent = "";
                if (onEmpty) {
                    onEmpty();
                }
                return;
            }
            timer = setTimeout(function () {
                request = new AbortController();
                status.textContent = "Pesquisando…";
                const eventId = input.dataset.evento;
                const url = input.dataset.url + "?q=" + encodeURIComponent(term)
                    + (eventId ? "&event_id=" + encodeURIComponent(eventId) : "");
                fetchJson(url, request.signal)
                    .then(function (items) {
                        render(items);
                        results.dataset.termo = term;
                    })
                    .catch(function (error) {
                        if (error.name !== "AbortError") {
                            status.textContent = failure;
                        }
                    });
            }, 300);
        });
    }

    /**
     * Enter na busca usa o primeiro resultado, em vez de enviar o formulário. Só
     * quando a lista já responde ao texto digitado, para não escolher outro.
     * @param {HTMLInputElement} input Campo de busca de remoteSearch.
     * @param {HTMLElement} results Lista de resultados.
     */
    function pickFirstOnEnter(input, results) {
        input.addEventListener("keydown", function (event) {
            if (event.key !== "Enter") {
                return;
            }
            event.preventDefault();
            const first = results.querySelector("button");
            const term = input.value.trim();
            if (first && term && results.dataset.termo === term) {
                first.click();
            }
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
         * @param {string} label Rótulo acessível do botão.
         * @param {string} className Classes do botão.
         * @returns {HTMLLIElement} Linha.
         */
        const fiscalRow = function (name, label, className) {
            const item = document.createElement("li");
            item.className = "fiscal-linha";
            item.dataset.nome = name;
            const span = document.createElement("span");
            span.textContent = name;
            const button = document.createElement("button");
            button.type = "button";
            button.className = "botao-linha " + className;
            button.title = label;
            button.setAttribute("aria-label", label);
            item.append(span, button);
            return item;
        };

        const addFiscal = function (fiscal) {
            const item = fiscalRow(fiscal.name, "Remover " + fiscal.name, "icone-remover fiscal-remover teste-remover");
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
                const row = fiscalRow(fiscal.name, "Adicionar " + fiscal.name, "icone-adicionar fiscal-adicionar");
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
    // O painel (common/partials/entity_fields.html) mostra uma etapa por vez, em data-etapa:
    // fechada (sem entidade), escolher, escolhida (o ID vai em entity_id) e nova (só
    // nela os campos ficam habilitados e são enviados). Os responsáveis têm as suas:
    // lista, busca e dados.
    const MAX_SEARCH_RESULTS = 10; // O mesmo limite das buscas do servidor.
    const MAX_RECENT_ENTITIES = 5;
    const entityPanel = document.getElementById("entidade-painel");
    const entityRequired = entityPanel.hasAttribute("data-obrigatoria");
    const entitySearch = document.getElementById("entidade-busca");
    const entityResults = document.getElementById("entidade-resultados");
    const entityStatus = document.getElementById("entidade-status");
    const entityError = document.getElementById("entidade-erro");
    const entityId = document.getElementById("entidade-id");
    const entityFields = document.getElementById("entidade-campos");
    const entityExisting = document.getElementById("entidade-existente");
    const entityProfiles = Array.from(entityFields.querySelectorAll('input[name="entity_profile_code"]'));
    const entityInputs = {
        name: document.getElementById("entidade-nome"),
        document: document.getElementById("entidade-documento"),
    };
    const entityDocumentLabel = document.getElementById("entidade-documento-rotulo");
    const ENTITY_DOCUMENT_LABELS = {
        PF: "CPF",
        PJ: "CNPJ",
        ESTRANGEIRO: "Passaporte ou documento estrangeiro",
    };
    const DEFAULT_PROFILE = "PJ"; // O caso mais comum; o fiscal troca se precisar.
    // Contato da pessoa física, que é a própria responsável.
    const ownContact = document.getElementById("entidade-contato");
    const ownLinked = document.getElementById("entidade-contato-vinculado");
    const ownEmail = document.getElementById("entidade-email");
    const ownPhone = document.getElementById("entidade-telefone");

    // Null no registro sem responsáveis (UTE): as funções deles não fazem nada.
    const responsiblePanel = document.getElementById("responsaveis");
    const responsibleList = document.getElementById("responsaveis-lista");
    const responsibleCounter = document.getElementById("responsaveis-contagem");
    const responsibleError = document.getElementById("responsavel-erro");
    const responsibleStatus = document.getElementById("responsavel-status");
    const previousPanel = document.getElementById("responsaveis-anteriores");
    const responsibleNew = document.getElementById("responsavel-novo");
    const responsibleSearch = document.getElementById("responsavel-busca");
    const responsibleResults = document.getElementById("responsavel-resultados");
    const responsibleClose = document.getElementById("responsavel-fechar");
    const responsibleForeign = document.getElementById("responsavel-estrangeiro");
    const responsibleAdd = document.getElementById("responsavel-adicionar");
    const responsibleInputs = {
        name: document.getElementById("responsavel-nome"),
        document: document.getElementById("responsavel-documento"),
        phone: document.getElementById("responsavel-telefone"),
        email: document.getElementById("responsavel-email"),
    };
    let responsibleRequest = null;
    let existingRequest = null;
    // Entidade cadastrada com o documento digitado na nova, ou null.
    let existingEntity = null;
    // Entidades do evento, lidas uma vez; null enquanto não chegam.
    let eventEntities = null;
    // Quem representou a entidade em outros eventos: sugestões, nada é vinculado sozinho.
    let previousPeople = [];
    // Cartão em correção, ou null quando os campos incluem uma pessoa nova.
    let editingItem = null;

    /**
     * Mostra só as partes da etapa atual (data-etapas) de um painel.
     * @param {HTMLElement} panel Painel da entidade ou dos responsáveis.
     * @param {string} step Etapa.
     */
    function showStep(panel, step) {
        panel.dataset.etapa = step;
        panel.querySelectorAll("[data-etapas]").forEach(function (part) {
            // O painel dos responsáveis fica dentro do da entidade e tem as próprias etapas.
            if (part.parentElement.closest("[data-etapa]") === panel) {
                part.hidden = !part.dataset.etapas.split(" ").includes(step);
            }
        });
    }

    /** @returns {string} Perfil da entidade (CO_PERFIL), ou "" sem um. */
    function entityProfile() {
        const checked = entityProfiles.find(function (radio) { return radio.checked; });
        return checked ? checked.value : "";
    }

    /**
     * Documento sem pontuação e em maiúsculas, como o servidor o grava.
     * @param {string} value Documento digitado.
     * @returns {string} Documento para comparar.
     */
    function plainDocument(value) {
        return value.replace(/[.\-/\s]/g, "").toUpperCase();
    }

    /**
     * Documento com o nome dele, igual à macro document_text do template.
     * @param {string} code Documento gravado ou digitado.
     * @param {string} kind PF, PJ, ESTRANGEIRO ou PASSAPORTE.
     * @returns {string} Ex.: "CNPJ 27.865.757/0001-02".
     */
    function documentText(code, kind) {
        const plain = plainDocument(code);
        if (!plain) {
            return "Sem documento";
        }
        if (kind === "PF" && plain.length === 11) {
            return "CPF " + plain.replace(/^(.{3})(.{3})(.{3})(.{2})$/, "$1.$2.$3-$4");
        }
        if (kind === "PJ" && plain.length === 14) {
            return "CNPJ " + plain.replace(/^(.{2})(.{3})(.{3})(.{4})(.{2})$/, "$1.$2.$3/$4-$5");
        }
        return ({ PF: "CPF", PJ: "CNPJ", PASSAPORTE: "Passaporte" }[kind] || "Documento") + " " + code;
    }

    /**
     * Cria um elemento com texto.
     * @param {string} tag Nome do elemento.
     * @param {string} text Texto exibido.
     * @param {string} [className] Classe CSS.
     * @returns {HTMLElement} Elemento.
     */
    function textElement(tag, text, className) {
        const element = document.createElement(tag);
        element.textContent = text;
        element.className = className || "";
        return element;
    }

    /**
     * Item de resultado que é um botão só, fácil de tocar: nome, documento e nota.
     * @param {string} action Verbo lido pelo leitor de tela, como "Usar".
     * @param {string} name Nome da entidade ou da pessoa.
     * @param {string} code Documento, com o nome dele.
     * @param {string} note O que mais ajudar a reconhecê-la, ou "".
     * @param {Function} choose Chamada no toque.
     * @returns {HTMLLIElement} Item pronto para a lista.
     */
    function optionItem(action, name, code, note, choose) {
        const item = document.createElement("li");
        const button = document.createElement("button");
        button.type = "button";
        button.className = "entidade-opcao";
        const title = document.createElement("strong");
        title.append(textElement("span", action + " ", "sr-only"), name);
        button.append(title, " ", textElement("span", code, "entidade-opcao-documento"));
        if (note) {
            button.append(" ", textElement("span", note));
        }
        button.addEventListener("click", choose);
        item.append(button);
        return item;
    }

    /**
     * Avisa que a busca pode ter mais resultados do que os exibidos.
     * @param {Object[]} items Resultados.
     * @param {string} plural Nome deles, como "entidades".
     * @param {string} fields O que digitar para achar os demais.
     * @returns {string} Aviso, ou "" abaixo do limite.
     */
    function limitNotice(items, plural, fields) {
        return items.length < MAX_SEARCH_RESULTS
            ? ""
            : "Mostrando " + items.length + " " + plural + ". Se não achar, continue digitando " + fields + ".";
    }

    /**
     * Leva um texto buscado aos campos de um cadastro novo: número é documento; o resto, nome.
     * @param {string} text Texto que estava na busca.
     * @param {{name: HTMLInputElement, document: HTMLInputElement}} inputs Campos.
     */
    function fillFromSearch(text, inputs) {
        if (text) {
            (/^[\d.\-/\s]+$/.test(text) ? inputs.document : inputs.name).value = text;
        }
    }

    // Entidade

    /**
     * Troca a etapa do painel da entidade.
     * @param {string} step fechada, escolher, escolhida ou nova.
     * @param {boolean} [focus] Leva o foco ao início da etapa: o botão tocado some.
     *     Não vai ao campo de busca, para o teclado do celular não cobrir a lista.
     */
    function setEntityStep(step, focus) {
        showStep(entityPanel, step);
        const isNew = step === "nova";
        // Campo desabilitado não é enviado: com entidade escolhida vale só o entity_id.
        entityProfiles.concat(Object.values(entityInputs)).forEach(function (input) {
            input.disabled = !isNew;
        });
        entityProfiles.concat(entityInputs.name).forEach(function (input) {
            input.required = isNew;
        });
        entityError.textContent = "";
        if (step === "escolher") {
            showEventEntities();
        }
        refreshProfile();
        if (focus) {
            entityPanel.querySelector('[data-etapas="' + step + '"] [data-foco]').focus();
        }
    }

    /**
     * Preenche o painel com uma entidade cadastrada, ou limpa com null. Não troca a etapa.
     * @param {Object|null} entity Entidade no formato de entity_json.
     */
    function fillEntity(entity) {
        entityId.value = entity ? entity.id : "";
        Object.keys(entityInputs).forEach(function (key) {
            entityInputs[key].value = entity ? entity[key] : "";
        });
        entityProfiles.forEach(function (radio) {
            radio.checked = Boolean(entity) && radio.value === entity.profile;
        });
        document.getElementById("entidade-escolhida-nome").textContent = entity ? entity.name : "";
        document.getElementById("entidade-escolhida-documento").textContent = entity
            ? documentText(entity.document, entity.profile)
            : "";
        entitySearch.value = "";
        // O contato da pessoa física é da entidade anterior; o da nova vem dos vinculados.
        if (responsiblePanel) {
            ownEmail.value = "";
            ownPhone.value = "";
        }
        showExisting(null);
    }

    /**
     * Usa uma entidade cadastrada, com quem já a representa no evento.
     * @param {Object} entity Entidade no formato de entity_json.
     */
    function chooseEntity(entity) {
        fillEntity(entity);
        setEntityStep("escolhida", true);
        loadLinkedResponsibles(entity);
    }

    /**
     * Deixa o painel sem entidade nem responsáveis: eles eram da anterior.
     * @param {string} step Etapa seguinte: escolher ou fechada.
     */
    function clearEntity(step) {
        if (responsibleRequest) {
            responsibleRequest.abort();
        }
        previousPeople = [];
        if (responsiblePanel) {
            responsibleList.replaceChildren();
            responsibleError.textContent = "";
            responsibleStatus.textContent = "";
        }
        fillEntity(null);
        setResponsibleStep("lista");
        setEntityStep(step, true);
    }

    /**
     * Abre os campos de uma entidade nova, já com o texto buscado. Sem perfil marcado,
     * sugere pessoa física para um CPF e o perfil padrão para o resto.
     */
    function openNewEntity() {
        fillFromSearch(entitySearch.value.trim(), entityInputs);
        const length = plainDocument(entityInputs.document.value).length;
        const guess = length === 11 ? "PF" : DEFAULT_PROFILE;
        if (!entityProfile()) {
            entityProfiles.forEach(function (radio) { radio.checked = radio.value === guess; });
        }
        setEntityStep("nova", true);
        setResponsibleStep(responsibleItems().length ? "lista" : "busca");
        checkExisting();
    }

    /**
     * Linha de uma entidade: o documento distingue as de mesmo nome.
     * @param {Object} entity Entidade no formato da rota lookup_entities.
     * @returns {HTMLLIElement} Item pronto para a lista.
     */
    function entityOption(entity) {
        const total = entity.responsibles;
        let note = "";
        if (total && entity.profile !== "PF") {
            note = total + (total === 1 ? " responsável" : " responsáveis");
        } else if (entity.last_event) {
            note = "Último evento: " + entity.last_event;
        }
        return optionItem(
            "Usar", entity.name, documentText(entity.document, entity.profile), note,
            function () { chooseEntity(entity); },
        );
    }

    /**
     * Mostra entidades em grupos com título; grupo vazio não aparece.
     * @param {Array<[string, Object[]]>} groups Pares de título e entidades.
     */
    function showEntities(groups) {
        entityResults.replaceChildren.apply(entityResults, groups
            .filter(function (group) { return group[1].length; })
            .flatMap(function (group) {
                const list = textElement("ul", "", "entidade-opcoes");
                list.setAttribute("aria-label", group[0]);
                list.append.apply(list, group[1].map(entityOption));
                return [textElement("h4", group[0], "entidade-subtitulo"), list];
            }));
    }

    /** Lista as entidades mais recentes do evento, lidas do servidor na primeira vez. */
    function showEventEntities() {
        if (entityPanel.disabled || !entityPanel.dataset.evento) {
            return;
        }
        if (eventEntities) {
            showEntities([["Neste evento", eventEntities.slice(0, MAX_RECENT_ENTITIES)]]);
            if (eventEntities.length > MAX_RECENT_ENTITIES) {
                const more = textElement("button", "Ver todas (" + eventEntities.length + ")", "btn btn-secondary");
                more.type = "button";
                more.addEventListener("click", function () {
                    showEntities([["Neste evento", eventEntities]]);
                    // O botão some: o foco segue na primeira entidade que ele revelou.
                    entityResults.querySelectorAll(".entidade-opcao")[MAX_RECENT_ENTITIES].focus();
                });
                const actions = textElement("div", "", "acoes entidade-acoes");
                actions.append(more);
                entityResults.append(actions);
            }
            entityStatus.textContent = eventEntities.length
                ? ""
                : "Nenhuma entidade neste evento ainda. Busque uma já cadastrada ou cadastre a nova.";
            return;
        }
        showEntities([]);
        const url = entitySearch.dataset.url + "?event_id=" + encodeURIComponent(entityPanel.dataset.evento);
        fetchJson(url)
            .then(function (entities) {
                eventEntities = entities;
                // Nesse meio-tempo o fiscal pode ter buscado algo.
                if (!entitySearch.value.trim()) {
                    showEventEntities();
                }
            })
            // A lista é só um atalho: sem ela, a busca continua funcionando.
            .catch(function () {});
    }

    remoteSearch(
        entitySearch, entityResults, entityStatus,
        function (entities) {
            const inEvent = entities.filter(function (entity) { return entity.in_event; });
            const others = entities.filter(function (entity) { return !entity.in_event; });
            showEntities([
                ["Neste evento", inEvent],
                [inEvent.length ? "Outras cadastradas" : "Cadastradas", others],
            ]);
            entityStatus.textContent = entities.length
                ? limitNotice(entities, "entidades", "o nome, CNPJ ou CPF")
                : "Nenhuma entidade encontrada. Cadastre a nova.";
        },
        "Não foi possível buscar as entidades. Tente novamente.",
        showEventEntities,
    );
    pickFirstOnEnter(entitySearch, entityResults);

    /**
     * Avisa que o documento da entidade nova já está cadastrado e oferece usá-la.
     * @param {Object|null} entity Entidade encontrada, ou null para tirar o aviso.
     */
    function showExisting(entity) {
        existingEntity = entity;
        entityExisting.hidden = !entity;
        document.getElementById("entidade-existente-nome").textContent = entity ? entity.name : "";
    }

    /** Procura o CPF ou CNPJ digitado entre as entidades do mesmo perfil. */
    function checkExisting() {
        showExisting(null);
        if (existingRequest) {
            existingRequest.abort();
        }
        const profile = entityProfile();
        const code = plainDocument(entityInputs.document.value);
        // Documento estrangeiro não tem formato garantido e o servidor não o compara.
        if (code.length < 2 || (profile !== "PF" && profile !== "PJ")) {
            return;
        }
        existingRequest = new AbortController();
        fetchJson(entitySearch.dataset.url + "?q=" + encodeURIComponent(code), existingRequest.signal)
            .then(function (entities) {
                showExisting(entities.find(function (entity) {
                    return entity.profile === profile && plainDocument(entity.document) === code;
                }) || null);
            })
            // Sem a conferência aqui, o servidor recusa o documento repetido ao salvar.
            .catch(function () {});
    }

    document.getElementById("entidade-cadastrar").addEventListener("click", openNewEntity);
    document.getElementById("entidade-trocar").addEventListener("click", function () { clearEntity("escolher"); });
    // Volta sem perder o digitado: "Cadastrar nova" o traz de novo.
    document.getElementById("entidade-voltar").addEventListener("click", function () {
        entitySearch.value = "";
        setEntityStep("escolher", true);
    });
    document.getElementById("entidade-identificar").addEventListener("click", function () {
        setEntityStep("escolher", true);
    });
    entityPanel.querySelectorAll("[data-sem-entidade]").forEach(function (button) {
        button.addEventListener("click", function () { clearEntity("fechada"); });
    });
    document.getElementById("entidade-usar-existente").addEventListener("click", function () {
        chooseEntity(existingEntity);
    });
    entityInputs.document.addEventListener("input", function () { showExisting(null); });
    entityInputs.document.addEventListener("change", checkExisting);
    entityProfiles.forEach(function (radio) {
        radio.addEventListener("change", function () {
            refreshProfile();
            checkExisting();
        });
    });

    /**
     * Ajusta o painel à etapa e ao perfil. Pessoa física (nova ou cadastrada): CPF
     * obrigatório e, no lugar dos responsáveis, o contato dela; já vinculada ao
     * evento, os campos vêm com o contato gravado, que pode ser corrigido. O
     * servidor ignora as listas responsible_* de pessoa física. Na entidade nova,
     * os responsáveis esperam o perfil.
     */
    function refreshProfile() {
        const step = entityPanel.dataset.etapa;
        const code = entityProfile();
        const isPerson = code === "PF";
        const hasEntity = step === "escolhida" || step === "nova";
        entityDocumentLabel.textContent = ENTITY_DOCUMENT_LABELS[code] || "Documento";
        // Sem responsáveis (UTE), a empresa também só é reconhecida pelo documento.
        const needsDocument = isPerson || (!responsiblePanel && code === "PJ");
        if (needsDocument) {
            entityDocumentLabel.append(" ", textElement("span", "*", "obrigatorio"));
        }
        entityInputs.document.required = needsDocument && step === "nova";
        // O CNPJ pode ter letras: teclado numérico só para CPF.
        entityInputs.document.inputMode = isPerson ? "numeric" : "text";
        if (!responsiblePanel) {
            return;
        }
        responsiblePanel.hidden = !hasEntity || isPerson || (!code && !responsibleItems().length);
        ownContact.hidden = !hasEntity || !isPerson;
        const linked = isPerson ? responsibleList.querySelector("[data-vinculado]") : null;
        ownLinked.hidden = !linked;
        ownLinked.textContent = linked
            ? "Já vinculada a este evento. Corrija o e-mail e o telefone se tiverem mudado."
            : "";
        if (linked && !ownEmail.value && !ownPhone.value) {
            const person = itemPerson(linked);
            ownEmail.value = person.email;
            ownPhone.value = person.phone;
        }
        // Campo desabilitado não é enviado: só pessoa física manda contato próprio.
        ownEmail.disabled = ownContact.hidden;
        ownPhone.disabled = ownContact.hidden;
    }

    // Responsáveis
    // Quem representa a entidade no evento. Cada cartão leva inputs hidden nas listas
    // paralelas responsible_* (responsible_ids vazio = pessoa nova), no formato da
    // macro responsible_item do template. O lápis leva o cartão aos campos para corrigir;
    // nome e contato corrigidos de uma pessoa cadastrada atualizam o cadastro dela.

    /** @returns {HTMLElement[]} Cartões dos responsáveis. */
    function responsibleItems() {
        return responsiblePanel ? Array.from(responsibleList.querySelectorAll("[data-responsavel]")) : [];
    }

    /**
     * Troca a etapa dos responsáveis: lista, busca ou dados. Sai da correção em curso.
     * @param {string} step Etapa.
     */
    function setResponsibleStep(step) {
        if (!responsiblePanel) {
            return;
        }
        if (editingItem) {
            editingItem.classList.remove("entidade-pessoa-em-edicao");
            editingItem = null;
        }
        Object.values(responsibleInputs).forEach(function (input) { input.value = ""; });
        responsibleForeign.checked = false;
        responsibleInputs.document.disabled = false;
        responsibleForeign.disabled = false;
        responsibleAdd.textContent = "Adicionar";
        responsibleError.textContent = "";
        if (step !== "dados") {
            responsibleSearch.value = "";
            responsibleResults.replaceChildren();
        }
        refreshDocumentHint();
        showStep(responsiblePanel, step);
        refreshResponsibles();
    }

    /**
     * Atualiza o contador e as sugestões, sem quem já está na lista. Sem ninguém
     * nela, não há para onde cancelar a busca.
     */
    function refreshResponsibles() {
        if (!responsiblePanel) {
            return;
        }
        const total = responsibleItems().length;
        responsibleCounter.textContent = total ? "(" + total + ")" : "";
        responsibleClose.hidden = !total;

        const listed = new Set(responsibleItems().map(function (item) { return itemPerson(item).id; }));
        const suggestions = previousPeople.filter(function (person) { return !listed.has(String(person.id)); });
        previousPanel.hidden = !suggestions.length;
        const list = previousPanel.querySelector("ul");
        list.replaceChildren.apply(list, suggestions.map(function (person) {
            return optionItem(
                "Adicionar", person.name, documentText(person.document, person.foreign ? "PASSAPORTE" : "PF"),
                person.event, function () { chooseResponsible(person); },
            );
        }));
    }

    /**
     * Sugere quem representou a entidade em outros eventos.
     * @param {number|string} id Entidade (ID_ENTIDADE).
     * @param {AbortSignal} signal Cancelado ao trocar de entidade.
     */
    function loadPreviousResponsibles(id, signal) {
        fetchJson(responsiblePanel.dataset.url + "?event_id=" + encodeURIComponent(entityPanel.dataset.evento)
            + "&entity_id=" + encodeURIComponent(id) + "&previous=true", signal)
            .then(function (people) {
                previousPeople = people;
                refreshResponsibles();
            })
            // São só um atalho: sem elas, a busca de pessoas continua funcionando.
            .catch(function () {});
    }

    /** Volta à lista ou, se ela estiver vazia, à busca: ao menos um é obrigatório. */
    function leaveResponsibleFields() {
        const hasPeople = responsibleItems().length > 0;
        setResponsibleStep(hasPeople ? "lista" : "busca");
        (hasPeople ? responsibleNew : responsibleSearch).focus();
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
     * Monta o cartão de um responsável, igual à macro responsible_item do template.
     * @param {{id: (number|string), name: string, document: string, foreign: boolean,
     *     email: string, phone: string}} person Pessoa; id vazio se for nova.
     * @param {boolean} linked Já vinculada à entidade no evento: não se remove.
     * @returns {HTMLLIElement} Cartão pronto para a lista.
     */
    function responsibleItem(person, linked) {
        const item = document.createElement("li");
        item.className = "entidade-pessoa";
        item.dataset.responsavel = "";
        const data = textElement("div", "", "entidade-pessoa-dados");
        data.append(
            textElement("strong", person.name),
            textElement("span", documentText(person.document, person.foreign ? "PASSAPORTE" : "PF")),
        );
        const contact = [person.phone, person.email].filter(Boolean).join(" · ");
        if (contact) {
            data.append(textElement("span", contact));
        }
        if (linked) {
            item.dataset.vinculado = "";
            data.append(textElement("span", "Já representa a entidade neste evento", "entidade-pessoa-vinculo"));
        }
        data.append(
            hiddenInput("responsible_ids", person.id ? String(person.id) : ""),
            hiddenInput("responsible_names", person.name),
            hiddenInput("responsible_document_codes", person.document),
            hiddenInput("responsible_is_foreign", person.foreign ? "1" : "0"),
            hiddenInput("responsible_emails", person.email),
            hiddenInput("responsible_phone_codes", person.phone),
        );
        const edit = textElement("button", "", "botao-linha icone-editar teste-editar");
        edit.type = "button";
        edit.title = "Editar responsável " + person.name;
        edit.setAttribute("aria-label", edit.title);
        item.append(data, edit);
        if (!linked) {
            item.append(removeButton("Remover responsável " + person.name));
        }
        return item;
    }

    /**
     * Lê a pessoa de um cartão, pelos inputs hidden.
     * @param {HTMLElement} item Cartão.
     * @returns {{id: string, name: string, document: string, foreign: boolean,
     *     email: string, phone: string}} Pessoa.
     */
    function itemPerson(item) {
        const value = function (name) {
            return item.querySelector('input[name="' + name + '"]').value;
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

    /** @returns {Object[]} Pessoas dos cartões, menos a que está em correção. */
    function otherPeople() {
        return responsibleItems()
            .filter(function (item) { return item !== editingItem; })
            .map(itemPerson);
    }

    /** A dica e o teclado do campo acompanham a caixa "Passaporte". */
    function refreshDocumentHint() {
        const foreign = responsibleForeign.checked;
        responsibleInputs.document.placeholder = foreign ? "Número do passaporte" : "CPF, só números";
        responsibleInputs.document.inputMode = foreign ? "text" : "numeric";
    }

    /**
     * Leva um cartão aos campos, para corrigir. O documento de pessoa cadastrada
     * fica travado: é o que a identifica.
     * @param {HTMLElement} item Cartão a corrigir.
     */
    function editResponsible(item) {
        setResponsibleStep("dados");
        const person = itemPerson(item);
        editingItem = item;
        item.classList.add("entidade-pessoa-em-edicao");
        responsibleInputs.name.value = person.name;
        responsibleInputs.document.value = person.document;
        responsibleInputs.email.value = person.email;
        responsibleInputs.phone.value = person.phone;
        responsibleForeign.checked = person.foreign;
        responsibleInputs.document.disabled = Boolean(person.id);
        responsibleForeign.disabled = Boolean(person.id);
        refreshDocumentHint();
        responsibleAdd.textContent = "Salvar alteração";
        responsibleInputs.name.focus();
    }

    /** Inclui a pessoa dos campos, ou grava a correção do cartão em edição. */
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
            id: editingItem ? itemPerson(editingItem).id : "",
            name: name,
            document: documentValue,
            foreign: foreign,
            email: responsibleInputs.email.value.trim(),
            phone: responsibleInputs.phone.value.trim(),
        };
        if (editingItem) {
            editingItem.replaceWith(responsibleItem(person, editingItem.hasAttribute("data-vinculado")));
            responsibleStatus.textContent = "Alteração de " + name + " pronta; é gravada ao salvar " + record + ".";
        } else {
            responsibleList.append(responsibleItem(person, false));
            responsibleStatus.textContent = "";
        }
        leaveResponsibleFields();
    }

    /**
     * Inclui na lista uma pessoa escolhida na busca.
     * @param {Object} person Pessoa no formato de responsible_json.
     */
    function chooseResponsible(person) {
        const isListed = otherPeople().some(function (other) { return other.id === String(person.id); });
        if (!isListed) {
            responsibleList.append(responsibleItem(person, false));
        }
        responsibleStatus.textContent = person.name + (isListed
            ? " já está na lista de responsáveis."
            : " foi adicionado. Use o lápis para corrigir os dados.");
        leaveResponsibleFields();
    }

    /**
     * Mostra os responsáveis já vinculados à entidade escolhida. Quem já está na
     * lista (informado antes de achar a entidade) não é repetido. Sem ninguém,
     * abre a busca: ao menos um é obrigatório.
     * @param {Object} entity Entidade no formato de entity_json.
     */
    function loadLinkedResponsibles(entity) {
        if (!responsiblePanel) {
            return;
        }
        responsibleList.querySelectorAll("[data-vinculado]").forEach(function (item) { item.remove(); });
        setResponsibleStep("lista");
        if (responsibleRequest) {
            responsibleRequest.abort();
        }
        const request = new AbortController();
        responsibleRequest = request;
        loadPreviousResponsibles(entity.id, request.signal);
        const url = responsiblePanel.dataset.url + "?event_id=" + encodeURIComponent(entityPanel.dataset.evento)
            + "&entity_id=" + encodeURIComponent(entity.id);
        fetchJson(url, request.signal)
            .then(function (people) {
                const listed = new Set(otherPeople().map(function (other) { return other.id; }));
                responsibleList.prepend.apply(responsibleList, people
                    .filter(function (person) { return !listed.has(String(person.id)); })
                    .map(function (person) { return responsibleItem(person, true); }));
                refreshResponsibles();
                // Quem já abriu a busca ou os campos nesse meio-tempo continua neles.
                if (!responsibleItems().length && responsiblePanel.dataset.etapa === "lista") {
                    setResponsibleStep("busca");
                }
                // Pessoa física já vinculada: o contato gravado preenche os campos dela.
                refreshProfile();
            })
            .catch(function (error) {
                if (error.name !== "AbortError") {
                    responsibleError.textContent = "Não foi possível buscar os responsáveis da entidade.";
                }
            });
    }

    if (responsiblePanel) {
        remoteSearch(
            responsibleSearch, responsibleResults, responsibleStatus,
            function (people) {
                responsibleStatus.textContent = people.length
                    ? limitNotice(people, "pessoas", "o nome ou o documento")
                    : "Ninguém encontrado. Cadastre a pessoa nova.";
                responsibleResults.replaceChildren.apply(responsibleResults, people.map(function (person) {
                    return optionItem(
                        "Adicionar", person.name, documentText(person.document, person.foreign ? "PASSAPORTE" : "PF"),
                        "", function () { chooseResponsible(person); },
                    );
                }));
            },
            "Não foi possível buscar as pessoas. Tente novamente.",
        );
        pickFirstOnEnter(responsibleSearch, responsibleResults);

        responsibleNew.addEventListener("click", function () {
            responsibleStatus.textContent = "";
            setResponsibleStep("busca");
            responsibleSearch.focus();
        });
        responsibleClose.addEventListener("click", function () {
            responsibleStatus.textContent = "";
            leaveResponsibleFields();
        });
        document.getElementById("responsavel-cadastrar").addEventListener("click", function () {
            const term = responsibleSearch.value.trim();
            responsibleStatus.textContent = "";
            setResponsibleStep("dados");
            fillFromSearch(term, responsibleInputs);
            (responsibleInputs.name.value ? responsibleInputs.document : responsibleInputs.name).focus();
        });
        document.getElementById("responsavel-cancelar").addEventListener("click", leaveResponsibleFields);
        responsibleList.addEventListener("click", function (event) {
            const button = event.target.closest(".teste-editar");
            if (button) {
                editResponsible(button.closest("li"));
            }
        });
        responsibleForeign.addEventListener("change", refreshDocumentHint);
        responsibleAdd.addEventListener("click", saveResponsible);
        addOnEnter(Object.values(responsibleInputs), saveResponsible);
        onRemoveClick(responsibleList, "li", function (item) {
            if (item === editingItem || !responsibleItems().length) {
                leaveResponsibleFields();
            }
            refreshResponsibles();
        });
    }

    // Estado inicial: a etapa vem do servidor.
    setEntityStep(entityPanel.dataset.etapa);
    refreshResponsibles();
    if (!entityPanel.disabled) {
        if (!responsibleItems().length) {
            setResponsibleStep("busca");
        }
        if (entityPanel.dataset.etapa === "nova") {
            checkExisting();
        }
        // Entidade que já veio escolhida do servidor.
        if (responsiblePanel && entityId.value) {
            responsibleRequest = new AbortController();
            loadPreviousResponsibles(entityId.value, responsibleRequest.signal);
        }
    }

    /**
     * Confere o painel antes de enviar, para não perder a viagem ao servidor.
     * @returns {boolean} Se o formulário pode seguir; senão, o motivo já está na tela.
     */
    function checkEntity() {
        const step = entityPanel.dataset.etapa;
        if (step === "fechada") {
            return true;
        }
        if (step === "escolher") {
            // Opcional e sem nada digitado, é o mesmo que não identificar.
            const isUntouched = !entityInputs.name.value.trim() && !entityInputs.document.value.trim()
                && !responsibleItems().length;
            if (!entityRequired && isUntouched) {
                return true;
            }
            entityError.textContent = "Escolha uma entidade ou cadastre a nova"
                + (entityRequired ? "." : ", ou toque em \"Deixar sem entidade\".");
            entitySearch.focus();
            return false;
        }
        if (existingEntity) {
            document.getElementById("entidade-usar-existente").focus();
            return false;
        }
        // Pessoa física é a própria responsável e dispensa a lista; a UTE não tem responsáveis.
        if (!responsiblePanel || entityProfile() === "PF") {
            return true;
        }
        // Dados digitados e não incluídos se perderiam sem aviso.
        const isPending = responsiblePanel.dataset.etapa === "dados" && (Boolean(editingItem)
            || Object.values(responsibleInputs).some(function (input) { return input.value.trim(); }));
        if (isPending) {
            responsibleError.textContent = "Toque em \"" + responsibleAdd.textContent
                + "\" para incluir os dados do responsável, ou em \"Cancelar\".";
            responsibleAdd.focus();
            return false;
        }
        if (!responsibleItems().length) {
            responsibleError.textContent = "Informe ao menos um responsável pela entidade.";
            (responsiblePanel.dataset.etapa === "dados" ? responsibleInputs.name : responsibleSearch).focus();
            return false;
        }
        return true;
    }

    form.addEventListener("submit", function (event) {
        if (!checkEntity()) {
            event.preventDefault();
        }
    });

    // --- 4. Frequências emitidas ---
    // A tabela diz como chama cada linha (data-item e data-itens): "emissão" no
    // teste, "frequência" na emissão suspeita.
    const emissionList = document.getElementById("emissoes-lista");
    if (emissionList) {
        const frequency = document.getElementById("emissao-frequencia");
        const bandwidth = document.getElementById("emissao-largura");
        const applicationType = document.getElementById("emissao-tipo-aplicacao");
        const emptyRow = emissionList.querySelector(".teste-emissoes-vazio");
        const counter = document.getElementById("emissoes-contagem");
        const emissionError = document.getElementById("emissao-erro");

        const emissionTable = emissionList.closest("table");
        const itemName = emissionTable.dataset.item || "emissão";
        const itemsName = emissionTable.dataset.itens || "emissões";
        // Emissões dos outros testes do evento, para o aviso de sobreposição.
        const eventEmissions = JSON.parse(emissionTable.dataset.emissoesEvento || "[]");
        // Frequências autorizadas pelas UTEs do evento e do grupo, para o mesmo aviso.
        const eventAuthorizations = JSON.parse(emissionTable.dataset.utesEvento || "[]");
        const uteSelect = form.querySelector('select[name="ute_id"]');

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
         * UTE indicada no próprio registro; com o campo oculto (outra licença), nenhuma.
         * @returns {string} ID da UTE, ou vazio.
         */
        function indicatedUte() {
            return uteSelect && !uteSelect.closest("[hidden]") ? uteSelect.value : "";
        }

        /**
         * Lista até três sobreposições e quantas ficaram de fora.
         * @param {string[]} items Textos das sobreposições.
         * @returns {string} Texto do aviso.
         */
        function overlapText(items) {
            return items.slice(0, 3).join("; ")
                + (items.length > 3 ? " e mais " + (items.length - 3) : "");
        }

        /**
         * Mostra a faixa ocupada de cada linha e avisa das sobreposições com as
         * outras linhas, com os outros testes do evento e com as UTEs, menos a
         * indicada no registro, que autoriza o próprio uso. Só avisa: o envio segue.
         */
        function refreshOverlaps() {
            const rows = Array.from(emissionList.querySelectorAll("tr[data-emissao]"));
            const ranges = rows.map(function (row) {
                return occupiedRange(
                    row.querySelector('input[name="frequencies_mhz"]').value,
                    row.querySelector('input[name="bandwidths_khz"]').value
                );
            });
            const indicated = indicatedUte();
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
                const authorized = [];
                eventAuthorizations.forEach(function (item) {
                    const other = occupiedRange(item.frequency, item.bandwidth);
                    if (item.ute_id !== indicated && overlaps(range, other)) {
                        authorized.push(item.entity + " · " + rangeText(other) + " MHz");
                    }
                });
                const warnings = [];
                if (conflicts.length) {
                    warnings.push("Sobrepõe " + overlapText(conflicts));
                }
                if (authorized.length) {
                    warnings.push("UTE · " + overlapText(authorized));
                }
                const cell = row.querySelector(".teste-emissao-faixa");
                cell.textContent = rangeText(range);
                warnings.forEach(function (text) {
                    const warning = document.createElement("span");
                    warning.className = "teste-emissao-aviso";
                    warning.textContent = text;
                    cell.append(warning);
                });
                row.classList.toggle("teste-emissao-sobreposta", warnings.length > 0);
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
            const name = itemName + " " + frequency.value + " MHz";
            actions.append(window.EditableList.editButton("Editar " + name), " ", removeButton("Remover " + name));
            row.append(actions);
            editor.place(row, emissionList);
            refreshEmissions();
            clearEmission();
            frequency.focus();
        }

        /** Esvazia frequência e largura; o tipo de aplicação costuma se repetir. */
        function clearEmission() {
            frequency.value = "";
            bandwidth.value = "";
            emissionError.textContent = "";
        }

        const editor = window.EditableList.setup({
            list: emissionList,
            itemSelector: "tr[data-emissao]",
            getEntry: function () { return frequency.closest(".teste-emissao-linha"); },
            getAddButton: function () { return document.getElementById("emissao-adicionar"); },
            fill: function (row) {
                const value = function (name) { return row.querySelector('input[name="' + name + '"]').value; };
                frequency.value = value("frequencies_mhz").replace(",", ".");
                bandwidth.value = value("bandwidths_khz");
                applicationType.value = value("application_type_ids");
                emissionError.textContent = "";
                frequency.focus();
            },
            clear: clearEmission,
        });

        document.getElementById("emissao-adicionar").addEventListener("click", addEmission);
        addOnEnter([frequency, bandwidth, applicationType], addEmission);
        onRemoveClick(emissionList, "tr", refreshEmissions);
        // No formulário, e não no campo: roda depois que o JS do módulo mostra ou
        // esconde a UTE conforme a licença.
        form.addEventListener("change", function (event) {
            if (["ute_id", "license_code"].includes(event.target.name)) {
                refreshOverlaps();
            }
        });
        refreshEmissions();
    }

    // --- 5. Anexos ---
    // O campo de arquivo troca a seleção a cada escolha; aqui as escolhas se somam
    // em chosenFiles, devolvidas ao campo por um DataTransfer para irem no envio.
    const fileInput = document.getElementById("anexos-arquivos");
    if (fileInput) {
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
    }

    // Utilidades para o JS do módulo, carregado depois deste arquivo.
    window.RecordForm = {
        form: form,
        hiddenInput: hiddenInput,
        removeButton: removeButton,
        onRemoveClick: onRemoveClick,
        addOnEnter: addOnEnter,
    };
})();
