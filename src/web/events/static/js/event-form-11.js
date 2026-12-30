/**
 * Formulário de evento, usado no cadastro e na consulta/edição.
 *
 * O arquivo é dividido em seções, na ordem em que o usuário costuma preencher:
 *
 * 1. Elementos da página: todas as referências ao HTML de events/templates/partials/event_form.html.
 * 2. Mapa: componente compartilhado (layout/static/js/map-picker-<n>.js), que
 *    preenche latitude e longitude e dispara change nelas.
 * 3. Município: consulta ao backend sempre que as coordenadas mudam.
 * 4. Equipe: responsável, busca de fiscais e campos ocultos da equipe. Os
 *    fiscais da ação ainda sem cadastro usam a chave `novo:<nome>` e são
 *    enviados pelo nome, para o servidor gravá-los com o evento.
 * 5. Ação de inspeção: verificação do código no eFiscaliza e sugestões de
 *    nome, datas e equipe a partir da ação.
 * 6. Confirmação: resumo exibido antes do envio.
 * 7. Grupo de eventos: campo que só aparece com a resposta Sim. O grupo decide se
 *    o evento pode ter teste e oferece as etiquetas dele: as do evento e as sem evento.
 * 8. Inicialização: registra os eventos e restaura o estado devolvido pelo
 *    servidor quando o formulário volta com erro.
 *
 * As funções só leem e alteram o estado; os listeners e as chamadas iniciais
 * ficam todos na seção 8.
 */

// =============================================================================
// 1. Elementos da página
// =============================================================================

const eventForm = document.getElementById("formulario-evento");
/** "consulta" na tela de consulta/edição; nos dois casos de cadastro, outro valor. */
const isQueryMode = eventForm.dataset.modo === "consulta";

// Dados do evento
const eventName = eventForm.elements.namedItem("name");
const startDateInput = document.getElementById("start_date");
const endDateInput = document.getElementById("end_date");
/** Editáveis à mão e preenchidos também pelo mapa (map-picker). */
const latitudeInput = document.getElementById("latitude");
const longitudeInput = document.getElementById("longitude");

const inGroupSelect = document.getElementById("in_group");
const eventGroupField = document.getElementById("campo-grupo-evento");
const eventGroupSelect = document.getElementById("event_group_id");
const labelingTestSelect = document.getElementById("has_labeling_test");
const labelingTestNotice = document.getElementById("aviso-teste-grupo");

// Etiquetas, no cadastro e na edição de quem pode mudá-las (events/partials/label_fields.html, controlado por label-fields-10.js)
const labelBlock = eventForm.querySelector(".etiquetas-bloco");
const labelRangesBox = labelBlock?.querySelector(".etiquetas-faixas");
const groupBatches = document.getElementById("etiquetas-grupo-evento");
const groupBatchesError = document.getElementById("etiquetas-grupo-erro");

// Município
/** Somente leitura. `data-consulta-url` traz o endereço da consulta. */
const municipalityInput = document.getElementById("municipio-evento");
/** Região `role="status"` que anuncia o andamento e o resultado da consulta. */
const municipalityStatus = document.getElementById("municipio-evento-status");

// Equipe
/** Não é enviado: updateTeam copia a escolha para os campos ocultos. */
const responsibleSelect = document.getElementById("responsible_fiscal_id");
const fiscalSearch = document.getElementById("buscar-fiscal-evento");
const searchResults = document.getElementById("resultados-fiscais-evento");
const searchStatus = document.getElementById("status-busca-fiscais");
const teamList = document.getElementById("equipe-fiscais-evento");
const emptyTeamMessage = document.getElementById("equipe-evento-vazia");
const teamTotal = document.getElementById("equipe-fiscais-total");
/**
 * Contém os campos ocultos enviados com o formulário: `responsible_fiscal_id` ou
 * `new_responsible_name`, e `fiscal_ids` e `new_fiscal_names`.
 */
const teamValues = document.getElementById("equipe-fiscais-valores");
const teamStatus = document.getElementById("status-equipe-evento");
/** Explica a cor dos fiscais novos; só aparece quando há algum na equipe. */
const newFiscaisNotice = document.getElementById("equipe-novos-aviso");

// Ação de inspeção
/** `data-acao-url` traz o endereço da verificação. */
const actionCodeInput = document.getElementById("codigo-acao-evento");
const verifyActionButton = document.getElementById("consultar-acao-evento");
/** Recebe `data-estado`, que o CSS usa para a cor e o ícone da verificação. */
const actionField = document.getElementById("campo-acao-evento");
const actionStatus = document.getElementById("status-acao-evento");
/** Exibe o identificador textual. Não é enviado: o servidor grava o que ele mesmo consulta. */
const actionTextInput = document.getElementById("texto-acao-evento");
/** Campo oculto com o comprovante assinado da verificação, conferido pelo servidor. */
const actionReceiptInput = document.getElementById("comprovante-acao-evento");
// Ação já cadastrada em outro evento
const registeredActionDialog = document.getElementById("acao-cadastrada-evento");
const registeredActionMessage = document.getElementById("mensagem-acao-cadastrada-evento");
const registeredActionLink = document.getElementById("consultar-acao-cadastrada-evento");
// Consulta em andamento: diálogo modal que bloqueia o formulário até a resposta
const actionLoadingDialog = document.getElementById("carregando-acao-evento");
const cancelActionLookupButton = document.getElementById("cancelar-consulta-acao-evento");

// Confirmação
const confirmationDialog = document.getElementById("confirmacao-evento");
const confirmSubmitButton = document.getElementById("confirmar-cadastro-evento");
const backToReviewButton = document.getElementById("voltar-revisao-evento");
const summaryMunicipality = document.getElementById("resumo-municipio-evento");

/** Presente quando o servidor devolveu o formulário com erro. */
const formError = document.getElementById("evento-form-erro");

// =============================================================================
// 2. Mapa
// =============================================================================

// O diálogo e o Leaflet são do componente compartilhado (layout/partials/map_picker.html).
// Ao confirmar o ponto, ele dispara change na longitude, e a seção 8 liga esse
// change à consulta do município.

// =============================================================================
// 3. Município
// =============================================================================

/**
 * Consulta em andamento. Uma nova consulta ou uma edição das coordenadas a cancela.
 * @type {AbortController | undefined}
 */
let municipalityLookup;
/** True enquanto a consulta não termina. O resumo só libera a confirmação depois dela. */
let isLookingUpMunicipality = false;

/** Cancela a consulta em andamento e limpa o município e a mensagem. */
function clearMunicipality() {
    municipalityLookup?.abort();
    isLookingUpMunicipality = false;
    municipalityInput.value = "";
    municipalityStatus.textContent = "";
}

/**
 * Identifica o município das coordenadas, se as duas estiverem preenchidas e válidas.
 * Uma resposta de consulta já cancelada é descartada.
 * @returns {Promise<void>}
 */
async function lookupMunicipality() {
    clearMunicipality();

    const latitude = latitudeInput.value;
    const longitude = longitudeInput.value;
    if (!latitude || !longitude ||
        !latitudeInput.validity.valid || !longitudeInput.validity.valid) {
        return;
    }

    const lookup = new AbortController();
    municipalityLookup = lookup;
    isLookingUpMunicipality = true;
    municipalityStatus.textContent = "Identificando município…";

    const params = new URLSearchParams({ latitude, longitude });
    try {
        const response = await fetch(`${municipalityInput.dataset.consultaUrl}?${params}`, {
            signal: lookup.signal,
        });
        if (!response.ok) throw new Error("Falha na consulta");

        // O backend devolve null quando o ponto não tem município único.
        const municipality = await response.json();
        if (lookup.signal.aborted) return;

        if (municipality) {
            municipalityInput.value = `${municipality.name} (${municipality.state})`;
            municipalityStatus.textContent = "";
        } else {
            municipalityStatus.textContent = "Nenhum município identificado nesse ponto.";
        }
    } catch {
        if (!lookup.signal.aborted) {
            municipalityStatus.textContent = "Não foi possível consultar o município.";
        }
    } finally {
        if (!lookup.signal.aborted) {
            isLookingUpMunicipality = false;
            // O resumo pode ter sido aberto enquanto a consulta corria.
            if (confirmationDialog.open) updateSummaryMunicipality();
        }
    }
}

// =============================================================================
// 4. Equipe
// =============================================================================

/** Quantos fiscais a busca mostra de uma vez. */
const MAX_SEARCH_RESULTS = 8;

/**
 * Normaliza um nome para busca, sem acentos e sem diferença de caixa.
 * @param {string} name Nome cadastrado ou texto digitado.
 * @returns {string} Texto usado na comparação.
 */
function normalizeSearchText(name) {
    return name.trim().normalize("NFD").replace(/\p{Diacritic}/gu, "").toLocaleLowerCase("pt-BR");
}

/** Prefixo da chave de um fiscal da ação ainda não cadastrado. */
const NEW_FISCAL_PREFIX = "novo:";

/**
 * Indica se a chave é de um fiscal ainda não cadastrado.
 * @param {string} key ID do fiscal ou chave `novo:<nome>`.
 * @returns {boolean} True para os fiscais novos.
 */
function isNewFiscal(key) {
    return key.startsWith(NEW_FISCAL_PREFIX);
}

/**
 * Fiscais cadastrados, lidos das opções do seletor de responsável. As opções
 * de fiscais novos entram por registerNewFiscal.
 * @type {Map<string, {name: string, searchKey: string}>}
 */
const fiscaisById = new Map(
    Array.from(responsibleSelect.options)
        .filter((option) => option.value && !("novo" in option.dataset))
        .map((option) => {
            const name = option.textContent.trim();
            return [option.value, { name, searchKey: normalizeSearchText(name) }];
        })
);

/**
 * Registra um fiscal da ação sem cadastro: entra na busca e no seletor.
 * Se o nome já tiver cadastro, por exemplo gravado numa tentativa anterior que
 * falhou, devolve o ID cadastrado.
 * @param {string} name Nome vindo do eFiscaliza.
 * @returns {string} ID cadastrado ou chave `novo:<nome>`.
 */
function registerNewFiscal(name) {
    const searchKey = normalizeSearchText(name);
    for (const [id, fiscal] of fiscaisById) {
        if (fiscal.searchKey === searchKey) return id;
    }
    const key = NEW_FISCAL_PREFIX + name;
    fiscaisById.set(key, { name, searchKey });
    let option = [...responsibleSelect.options].find((item) => item.value === key);
    if (!option) {
        option = new Option(`${name} (novo)`, key);
        responsibleSelect.add(option);
    }
    option.dataset.novo = "";
    return key;
}

// O responsável novo devolvido pelo servidor após um erro.
for (const option of responsibleSelect.querySelectorAll("option[data-novo]")) {
    const key = registerNewFiscal(option.value.slice(NEW_FISCAL_PREFIX.length));
    if (key !== option.value) {
        if (option.selected) responsibleSelect.value = key;
        option.remove();
    }
}

/**
 * Fiscais adicionados à equipe, além do responsável. Começa com os campos
 * ocultos que o servidor devolve quando o formulário volta com erro ou na consulta.
 * @type {Set<string>}
 */
const addedFiscais = new Set(
    Array.from(teamValues.querySelectorAll("input")).map((input) =>
        input.name === "new_fiscal_names" ? registerNewFiscal(input.value) : input.value
    )
);

/**
 * Esquece os fiscais novos: eles só valem com a ação que os trouxe.
 */
function forgetNewFiscais() {
    for (const key of [...fiscaisById.keys()].filter(isNewFiscal)) {
        fiscaisById.delete(key);
        addedFiscais.delete(key);
    }
    for (const option of responsibleSelect.querySelectorAll("option[data-novo]")) {
        option.remove();
    }
}

/**
 * Cria o item de lista de um fiscal, marcado como cadastrado (azul) ou novo
 * (amarelo, com ícone e o texto "Novo").
 * @param {string} key ID do fiscal ou chave `novo:<nome>`.
 * @returns {HTMLLIElement} Item com o nome e, nos novos, a marca.
 */
function createFiscalItem(key) {
    const item = document.createElement("li");
    item.className = "fiscal-linha";
    item.dataset.situacao = isNewFiscal(key) ? "novo" : "cadastrado";
    const name = document.createElement("span");
    name.className = "fiscal-nome";
    name.textContent = fiscaisById.get(key).name;
    item.append(name);
    if (isNewFiscal(key)) {
        const mark = document.createElement("span");
        mark.className = "fiscal-novo";
        mark.textContent = "Novo";
        mark.title = "Ainda não cadastrado. Será cadastrado ao salvar o evento.";
        item.append(mark);
    }
    return item;
}

/**
 * Cria o item de um fiscal com um botão de ação.
 * @param {string} key ID do fiscal ou chave `novo:<nome>`.
 * @param {{label: string, className: string, onClick: () => void}} button
 *     Rótulo acessível e dica, classe e ação do botão.
 * @returns {HTMLLIElement} Item pronto para inserir na lista.
 */
function createFiscalRow(key, { label, className, onClick }) {
    const item = createFiscalItem(key);
    const action = document.createElement("button");
    action.type = "button";
    action.className = `botao-linha ${className}`;
    action.title = label;
    action.setAttribute("aria-label", label);
    action.addEventListener("click", onClick);
    item.append(action);
    return item;
}

/** Mostra os fiscais que correspondem à busca e ainda não estão na equipe. */
function renderSearchResults() {
    const term = normalizeSearchText(fiscalSearch.value);
    searchResults.replaceChildren();
    searchStatus.textContent = "";
    if (!term) return;

    const matches = [...fiscaisById].filter(([id, fiscal]) =>
        id !== responsibleSelect.value && !addedFiscais.has(id) && fiscal.searchKey.includes(term)
    );

    for (const [id, fiscal] of matches.slice(0, MAX_SEARCH_RESULTS)) {
        searchResults.append(createFiscalRow(id, {
            label: `Adicionar ${fiscal.name}`,
            className: "icone-adicionar fiscal-adicionar",
            onClick: () => addFiscal(id),
        }));
    }

    if (!matches.length) {
        searchStatus.textContent = "Nenhum fiscal disponível corresponde à busca.";
    } else if (matches.length > MAX_SEARCH_RESULTS) {
        searchStatus.textContent =
            `Exibindo ${MAX_SEARCH_RESULTS} resultados. Refine a busca para ver outros nomes.`;
    }
}

/**
 * Adiciona um fiscal escolhido na busca e volta o foco à busca.
 * @param {string} id ID do fiscal.
 */
function addFiscal(id) {
    addedFiscais.add(id);
    fiscalSearch.value = "";
    updateTeam();
    teamStatus.textContent = `${fiscaisById.get(id).name} foi adicionado à equipe.`;
    fiscalSearch.focus();
}

/**
 * Remove um fiscal da equipe. Se ele veio da ação, deixa de ser sugestão dela.
 * @param {string} id ID do fiscal.
 */
function removeFiscal(id) {
    addedFiscais.delete(id);
    actionSuggestions.participants.delete(id);
    updateTeam();
    teamStatus.textContent = `${fiscaisById.get(id).name} foi removido da equipe.`;
    fiscalSearch.focus();
}

/**
 * Cria um campo oculto do formulário.
 * @param {string} name Atributo `name`.
 * @param {string} value Valor enviado.
 * @returns {HTMLInputElement} Campo pronto para inserir.
 */
function hiddenInput(name, value) {
    const input = document.createElement("input");
    input.type = "hidden";
    input.name = name;
    input.value = value;
    return input;
}

/**
 * Valor enviado de um fiscal: o nome, para os novos, ou o ID.
 * @param {string} key ID do fiscal ou chave `novo:<nome>`.
 * @returns {string} Valor do campo oculto.
 */
function submittedValue(key) {
    return isNewFiscal(key) ? fiscaisById.get(key).name : key;
}

/**
 * Redesenha a equipe e os campos ocultos a partir do estado. Os fiscais
 * cadastrados seguem pelo ID e os novos, pelo nome.
 */
function updateTeam() {
    teamList.replaceChildren();
    teamValues.replaceChildren();

    const responsible = responsibleSelect.value;
    const members = new Set([responsible, ...addedFiscais]);
    members.delete("");
    emptyTeamMessage.hidden = members.size > 0;
    newFiscaisNotice.hidden = ![...members].some(isNewFiscal);
    responsibleSelect.dataset.situacao = isNewFiscal(responsible) ? "novo" : "";
    teamTotal.textContent = members.size ? `(${members.size})` : "";

    for (const id of members) {
        const { name } = fiscaisById.get(id);
        if (id === responsible) {
            const item = createFiscalItem(id);
            const role = document.createElement("span");
            role.className = "fiscal-papel";
            role.textContent = "Responsável";
            item.append(role);
            teamList.append(item);
        } else {
            teamList.append(createFiscalRow(id, {
                label: `Remover ${name}`,
                className: "icone-remover fiscal-remover",
                onClick: () => removeFiscal(id),
            }));
        }
    }

    if (responsible) {
        teamValues.append(hiddenInput(
            isNewFiscal(responsible) ? "new_responsible_name" : "responsible_fiscal_id",
            submittedValue(responsible),
        ));
    }
    for (const id of addedFiscais) {
        teamValues.append(hiddenInput(
            isNewFiscal(id) ? "new_fiscal_names" : "fiscal_ids", submittedValue(id)
        ));
    }

    // O responsável e os adicionados saem dos resultados da busca.
    renderSearchResults();
}

/** Uma troca manual do responsável deixa de ser sugestão da ação. */
function changeResponsible() {
    actionSuggestions.responsible = "";
    updateTeam();
}

/**
 * Enter na busca adiciona o primeiro resultado, em vez de enviar o formulário.
 * @param {KeyboardEvent} event Tecla pressionada na busca.
 */
function addFirstResult(event) {
    if (event.key !== "Enter" || event.isComposing) return;
    event.preventDefault();
    searchResults.querySelector("button")?.click();
}

// =============================================================================
// 5. Ação de inspeção
// =============================================================================

/**
 * Identificador textual da ação verificada (ex.: ACAO_2026_00162), ou "" sem
 * verificação válida. Começa com o valor que o servidor devolve no campo.
 */
let actionIdentifier = actionTextInput.defaultValue;
/** Último código verificado, para avisar quando o usuário o altera. */
let verifiedCode = "";
/**
 * Verificação em andamento. Editar o código ou verificar de novo a cancela.
 * @type {AbortController | undefined}
 */
let actionLookup;

/**
 * Valores que a ação preencheu, separados do que o usuário digitou. Ao trocar
 * o código, só o que ainda está igual à sugestão é desfeito.
 */
const actionSuggestions = {
    name: "",
    /** ID do responsável sugerido. */
    responsible: "",
    /** @type {Set<string>} IDs de participantes adicionados pela ação. */
    participants: new Set(),
    /** @type {Map<HTMLInputElement, string>} Data sugerida por campo. */
    dates: new Map(),
};

/**
 * Mostra a situação da verificação por cor, ícone e texto.
 * @param {""|"consultando"|"verificada"|"pendente"|"alterada"|"erro"} state Situação
 *     atual. Os valores são lidos pelo CSS em `data-estado`.
 * @param {string} [message] Texto exibido e anunciado por leitores de tela.
 */
function showActionState(state, message = "") {
    actionField.dataset.estado = state;
    actionStatus.dataset.estado = state;
    actionStatus.textContent = message;
    actionCodeInput.setAttribute("aria-invalid", String(["pendente", "alterada", "erro"].includes(state)));
}

/** Indica se o código está vazio, ainda não foi verificado ou mudou depois da verificação. */
function showUnverifiedCode() {
    if (!actionCodeInput.value) {
        showActionState("");
    } else if (verifiedCode) {
        showActionState("alterada", `Código alterado. A ação verificada era a ${verifiedCode}. Verifique novamente.`);
    } else {
        showActionState("pendente", "Código ainda não verificado.");
    }
}

/**
 * Registra a ação verificada. Sem argumentos, descarta a verificação.
 * @param {string} [identifier] Identificador textual da ação.
 * @param {string} [receipt] Comprovante assinado pelo servidor.
 */
function setAction(identifier = "", receipt = "") {
    actionIdentifier = identifier;
    actionTextInput.value = identifier;
    actionReceiptInput.value = receipt;
}

/**
 * Considera sugestão da ação o que o servidor devolveu junto com ela após um erro,
 * já que não se sabe o que foi digitado. Na consulta, os dados são os gravados
 * no evento e não pertencem à ação.
 */
function restoreActionSuggestions() {
    if (!actionIdentifier || isQueryMode) return;
    actionSuggestions.name = eventName.value;
    actionSuggestions.responsible = responsibleSelect.value;
    for (const id of addedFiscais) actionSuggestions.participants.add(id);
    for (const input of [startDateInput, endDateInput]) {
        if (input.value) actionSuggestions.dates.set(input, input.value);
    }
}

/** Desfaz as sugestões da ação que o usuário não alterou e esquece as demais. */
function discardActionSuggestions() {
    const suggestions = actionSuggestions;
    if (suggestions.name && eventName.value === suggestions.name) eventName.value = "";
    suggestions.name = "";

    for (const [input, date] of suggestions.dates) {
        if (input.value === date) input.value = "";
    }
    suggestions.dates.clear();

    if (suggestions.responsible && responsibleSelect.value === suggestions.responsible) {
        responsibleSelect.value = "";
    }
    suggestions.responsible = "";

    for (const id of suggestions.participants) addedFiscais.delete(id);
    suggestions.participants.clear();
    if (isNewFiscal(responsibleSelect.value)) responsibleSelect.value = "";
    forgetNewFiscais();
    updateTeam();
}

/**
 * Preenche com os dados da ação apenas os campos vazios e registra o que foi sugerido.
 * @param {{name: string, start_date: ?string, end_date: ?string,
 *          responsible: ?number, participants: number[],
 *          new_responsible: ?string, new_participants: string[]}} action
 *     Resposta da verificação.
 */
function applyActionSuggestions(action) {
    const suggestions = actionSuggestions;
    if (!eventName.value.trim() && action.name) {
        suggestions.name = action.name;
        eventName.value = action.name;
    }

    for (const [input, date] of [[startDateInput, action.start_date], [endDateInput, action.end_date]]) {
        if (!input.value && date) {
            input.value = date;
            suggestions.dates.set(input, date);
        }
    }

    // Fiscais sem cadastro local entram como novos; o servidor os grava com o evento.
    const responsible = action.new_responsible
        ? registerNewFiscal(action.new_responsible)
        : String(action.responsible);
    if (!responsibleSelect.value && fiscaisById.has(responsible)) {
        suggestions.responsible = responsible;
        responsibleSelect.value = responsible;
    }
    const participants = [
        ...action.participants.map(String),
        ...action.new_participants.map(registerNewFiscal),
    ];
    for (const id of participants) {
        if (fiscaisById.has(id) && id !== responsibleSelect.value && !addedFiscais.has(id)) {
            suggestions.participants.add(id);
            addedFiscais.add(id);
        }
    }
    updateTeam();
}

/** Editar o código invalida a verificação e o que veio dela. */
function changeActionCode() {
    actionLookup?.abort();
    actionLookup = undefined;
    setAction();
    showUnverifiedCode();
    discardActionSuggestions();
}

/**
 * Avisa que a ação já pertence a outro evento e oferece abrir a consulta dele.
 * @param {string} message Frase do servidor que identifica o evento.
 * @param {URL} queryUrl Endereço da consulta do evento.
 */
function showRegisteredAction(message, queryUrl) {
    // Fecha o carregamento antes, para o foco ficar no novo diálogo.
    actionLoadingDialog.close();
    registeredActionMessage.textContent = message;
    registeredActionLink.href = queryUrl;
    registeredActionDialog.showModal();
}

/**
 * Verifica o código no backend, que confere o eFiscaliza e se a ação já tem evento.
 * Respostas: 200 com a ação, 404 sem ação, 409 com a ação já cadastrada (detail
 * traz a mensagem e query_url) e outras falhas como indisponibilidade.
 * @returns {Promise<void>}
 */
async function verifyAction() {
    if (!actionCodeInput.value || !actionCodeInput.validity.valid) {
        showActionState("erro", "Informe um código de ação válido.");
        actionCodeInput.focus();
        return;
    }

    actionLookup?.abort();
    const lookup = new AbortController();
    actionLookup = lookup;
    setAction();
    showActionState("consultando", "Verificando ação…");
    actionLoadingDialog.showModal();

    const params = new URLSearchParams({ code: actionCodeInput.value });
    // Na edição, a ação do próprio evento não conta como já cadastrada.
    if (eventForm.dataset.idEvento) params.set("event_id", eventForm.dataset.idEvento);
    try {
        const response = await fetch(`${actionCodeInput.dataset.acaoUrl}?${params}`, {
            signal: lookup.signal,
            cache: "no-store",
        });
        if (lookup.signal.aborted) return;

        if (response.status === 404) {
            showActionState("erro", "Nenhuma ação de inspeção encontrada para esse código.");
            return;
        }
        if (response.status === 409) {
            const { detail } = await response.json().catch(() => ({}));
            if (lookup.signal.aborted) return;
            const message = detail?.message || "Esta ação já está cadastrada em outro evento.";
            showActionState("erro", message);
            // query_url é relativo à verificação, não à página: o proxy define o prefixo.
            if (detail?.query_url) showRegisteredAction(message, new URL(detail.query_url, response.url));
            return;
        }
        if (!response.ok) throw new Error("Falha na consulta");

        const action = await response.json();
        if (lookup.signal.aborted) return;

        applyActionSuggestions(action);
        setAction(action.identifier, action.receipt);
        verifiedCode = actionCodeInput.value;
        showActionState("verificada", action.incomplete_team
            ? "Ação verificada. Revise a equipe: há fiscais sem correspondência no cadastro local."
            : "Ação verificada.");
    } catch (error) {
        if (!lookup.signal.aborted) {
            // Registra a causa: a mensagem ao usuário é a mesma para falha de rede e erro do script.
            console.error(error);
            showActionState("erro", "Não foi possível consultar a ação no eFiscaliza.");
        }
    } finally {
        // Uma consulta cancelada já fechou o diálogo e não deve fechar o de outra.
        if (actionLookup === lookup) {
            actionLookup = undefined;
            actionLoadingDialog.close();
        }
    }
}

/** Interrompe a consulta em andamento, por Esc ou pelo botão Cancelar do diálogo. */
function cancelActionLookup() {
    actionLoadingDialog.close();
    if (!actionLookup) return;
    actionLookup.abort();
    actionLookup = undefined;
    showActionState("pendente", "Consulta cancelada. Verifique a ação novamente.");
}

/** Mostra a situação inicial do código, inclusive quando o formulário volta com erro. */
function showInitialActionState() {
    if (actionIdentifier) {
        verifiedCode = actionCodeInput.value;
        // Na consulta, a ação gravada não foi verificada agora: só muda de situação se for alterada.
        if (!isQueryMode) showActionState("verificada", "Ação verificada.");
    } else {
        showUnverifiedCode();
    }
}

// =============================================================================
// 6. Confirmação
// =============================================================================

/** Deixa passar o envio disparado pelo botão de confirmação do resumo. */
let isSubmitConfirmed = false;

/**
 * Converte uma data do campo (aaaa-mm-dd) para dd/mm/aaaa.
 * @param {string} value Data do campo, possivelmente vazia.
 * @returns {string} Data formatada, ou vazia.
 */
function formatDate(value) {
    return value.split("-").reverse().join("/");
}

/**
 * Atualiza o município no resumo. A confirmação só é liberada quando a consulta
 * termina com um município identificado, que é obrigatório.
 */
function updateSummaryMunicipality() {
    summaryMunicipality.textContent =
        municipalityInput.value || municipalityStatus.textContent || "Não informado";
    confirmSubmitButton.disabled = isLookingUpMunicipality || !municipalityInput.value;
}

/**
 * Confere o município, que o navegador não valida por ser somente leitura.
 * Sem ele, tenta de novo a consulta (que pode ter falhado) ou pede as coordenadas.
 * @returns {boolean} True quando há município ou a consulta está em andamento.
 */
function hasMunicipality() {
    if (municipalityInput.value || isLookingUpMunicipality) return true;
    if (latitudeInput.value && longitudeInput.value) {
        lookupMunicipality();
    } else {
        municipalityStatus.textContent = "Informe a latitude e a longitude do evento.";
    }
    latitudeInput.focus();
    return false;
}

/**
 * Nome de um fiscal no resumo, com a indicação dos que serão cadastrados.
 * @param {string} key ID do fiscal ou chave `novo:<nome>`.
 * @returns {string} Nome exibido.
 */
function summaryName(key) {
    const { name } = fiscaisById.get(key);
    return isNewFiscal(key) ? `${name} (novo)` : name;
}

/** Monta o resumo com os valores atuais do formulário. */
function fillEventSummary() {
    const fields = eventForm.elements;
    const dates = [startDateInput.value, endDateInput.value].map(formatDate).filter(Boolean);
    const coordinates = [latitudeInput.value, longitudeInput.value].filter(Boolean);
    const responsible = responsibleSelect.value;
    const otherFiscais = [...addedFiscais]
        .filter((id) => id !== responsible)
        .map(summaryName);

    // As chaves completam os IDs resumo-<chave>-evento do diálogo.
    const values = {
        nome: eventName.value.trim(),
        acao: actionIdentifier,
        periodo: dates.join(" a "),
        coordenadas: coordinates.join(", "),
        responsavel: responsible && summaryName(responsible),
        equipe: otherFiscais.join(", "),
        teste: fields.namedItem("has_labeling_test").value === "1" ? "Sim" : "Não",
        observacao: fields.namedItem("notes").value.trim(),
    };
    // Sem o bloco, não há o que mudar nas etiquetas; label-fields-10.js desativa o bloco escondido.
    if (document.getElementById("resumo-etiquetas-evento")) {
        values.etiquetas = summarizeLabels();
    }
    for (const [key, value] of Object.entries(values)) {
        document.getElementById(`resumo-${key}-evento`).textContent = value || "Não informado";
    }
    updateSummaryMunicipality();
}

/**
 * Descreve as etiquetas do evento: as escolhidas do grupo, as que deixam de ser
 * dele e as faixas novas.
 * @returns {string} Ex.: "Do grupo: RIO (00001 a 02000); Proibido: …", ou vazio
 *     sem etiquetas.
 */
function summarizeLabels() {
    if (labelBlock.disabled) return "";
    const parts = [];
    const listBatches = (inputs) => inputs.map((input) => window.LabelFields.describe(readBatch(input))).join(", ");
    const linked = checkedBatches();
    if (linked.length) parts.push(`Do grupo: ${listBatches(linked)}`);
    const unlinked = offeredBatches().filter((input) => "doEvento" in input.dataset && !input.checked);
    if (unlinked.length) parts.push(`Voltam ao grupo: ${listBatches(unlinked)}`);
    const ranges = window.LabelFields.readRanges(labelRangesBox);
    for (const { value, text } of labelRangesBox.querySelector("select").options) {
        const typed = ranges.filter(({ scope }) => scope === value).map(window.LabelFields.describe);
        if (typed.length) parts.push(`${text}: ${typed.join(", ")}`);
    }
    return parts.join("; ");
}

/**
 * Intercepta o envio para mostrar o resumo. O envio só segue quando parte do
 * botão de confirmação, que liga isSubmitConfirmed.
 * @param {SubmitEvent} event Envio do formulário.
 */
function reviewBeforeSubmit(event) {
    if (isSubmitConfirmed) return;

    event.preventDefault();
    // Espera a verificação em andamento terminar.
    if (actionLookup) return;
    if (actionCodeInput.value && !actionIdentifier) {
        showActionState("erro", "Verifique a ação antes de salvar.");
        verifyActionButton.focus();
        return;
    }
    // Os demais campos obrigatórios têm `required`: o navegador os confere antes.
    if (!hasMunicipality()) return;
    fillEventSummary();
    confirmationDialog.showModal();
}

/** Envia o formulário a partir do resumo. */
function confirmSubmit() {
    isSubmitConfirmed = true;
    confirmSubmitButton.disabled = true;
    eventForm.requestSubmit();
    isSubmitConfirmed = false;
}

// =============================================================================
// 7. Grupo de eventos
// =============================================================================

/** True se o Sim do teste foi desfeito pelo grupo; volta com outro grupo. */
let isTestSuspended = false;

/** Sincroniza o campo de grupo, o teste e as etiquetas com a resposta do usuário. */
function syncEventGroup() {
    const inGroup = inGroupSelect.value === "1";
    eventGroupField.hidden = !inGroup;
    eventGroupSelect.disabled = !inGroup;
    eventGroupSelect.required = inGroup;
    syncLabelingTest(inGroup && eventGroupSelect.selectedOptions[0].dataset.teste === "0");
    if (labelBlock) syncGroupBatches(inGroup ? eventGroupSelect.value : "", inGroup);
}

/**
 * Trava a resposta do teste em Não quando o grupo não tem teste de etiquetagem.
 * @param {boolean} isBlocked Se o grupo escolhido não tem teste.
 */
function syncLabelingTest(isBlocked) {
    const yes = labelingTestSelect.querySelector('option[value="1"]');
    yes.disabled = isBlocked;
    labelingTestNotice.hidden = !isBlocked;
    if (isBlocked && yes.selected) {
        labelingTestSelect.value = "0";
        isTestSuspended = true;
    } else if (!isBlocked && isTestSuspended) {
        labelingTestSelect.value = "1";
        isTestSuspended = false;
    }
}

/**
 * Oferece as etiquetas do grupo: as deste evento e as que aguardam um. As proibidas são do grupo:
 * só o evento fora de um as cadastra.
 * @param {string} groupId Grupo escolhido, ou vazio.
 * @param {boolean} inGroup Se o evento faz parte de um grupo.
 */
function syncGroupBatches(groupId, inGroup) {
    labelRangesBox.setScopes(inGroup ? ["event"] : ["event", "forbidden"]);
    groupBatches.hidden = !groupId;
    groupBatchesError.textContent = "";
    let count = 0;
    for (const item of groupBatches.querySelectorAll("li[data-grupo]")) {
        item.hidden = item.dataset.grupo !== groupId;
        const input = item.querySelector('input[type="checkbox"]');
        // A já usada em testes fica à mostra, sem poder ser desmarcada.
        input.disabled = item.hidden || "usada" in input.dataset;
        if (!item.hidden) count += 1;
    }
    document.getElementById("etiquetas-grupo-vazia").hidden = count > 0;
    document.getElementById("etiquetas-grupo-dica").hidden = count === 0;
}

/**
 * Lê uma etiqueta do grupo no formato das faixas (LabelFields.readRanges).
 * @param {HTMLInputElement} input Caixa de seleção do lote.
 * @returns {object} Faixa, como ficará depois de ligada ao evento.
 */
function readBatch(input) {
    const { prefixo: code, primeira: first, ultima: last } = input.dataset;
    return { scope: "event", event: "", code, first, last };
}

/** @returns {HTMLInputElement[]} Etiquetas oferecidas do grupo escolhido. */
function offeredBatches() {
    return [...groupBatches.querySelectorAll('li:not([hidden]) input[type="checkbox"]')];
}

/** @returns {HTMLInputElement[]} Etiquetas do grupo marcadas para o evento. */
function checkedBatches() {
    return offeredBatches().filter((input) => input.checked);
}

/**
 * Desmarca a etiqueta do grupo que repete números de outra do evento.
 * @param {Event} event Mudança em uma das caixas de seleção.
 */
function checkGroupBatch({ target }) {
    groupBatchesError.textContent = "";
    if (!target.checked) return;
    const batch = readBatch(target);
    const others = checkedBatches().filter((input) => input !== target).map(readBatch);
    const conflict = [...others, ...window.LabelFields.readRanges(labelRangesBox)]
        .find((other) => window.LabelFields.conflicts(batch, other));
    if (!conflict) return;
    target.checked = false;
    groupBatchesError.textContent =
        `${window.LabelFields.describe(batch)} repete números de ${window.LabelFields.describe(conflict)}, já escolhida neste evento.`;
}

/**
 * Recusa a faixa digitada que já está no grupo, escolhida ou à espera de um evento.
 * @param {object} range Faixa digitada.
 * @returns {string|null} Mensagem, ou null se ela pode entrar.
 */
function findGroupConflict(range) {
    const { conflicts, describe } = window.LabelFields;
    const chosen = checkedBatches().map(readBatch).find((batch) => conflicts(range, batch));
    if (chosen) return `Há números repetidos em ${describe(chosen)}, já escolhida do grupo.`;
    // Sem marcar, só o mesmo prefixo impede: sedes diferentes podem repetir números.
    const waiting = offeredBatches()
        .map((input) => ({ ...readBatch(input), scope: "waiting" }))
        .find((batch) => conflicts(range, batch));
    return waiting ? `${describe(waiting)} já está no grupo: marque-a na lista acima em vez de digitá-la.` : null;
}

// =============================================================================
// 8. Inicialização
// =============================================================================

// O seletor de grupo é inicializado antes da equipe.
inGroupSelect.addEventListener("change", syncEventGroup);
eventGroupSelect.addEventListener("change", syncEventGroup);
labelingTestSelect.addEventListener("change", () => { isTestSuspended = false; });
if (labelBlock) {
    groupBatches.addEventListener("change", checkGroupBatch);
    labelRangesBox.findConflict = findGroupConflict;
}
syncEventGroup();

// Município: limpa enquanto o usuário digita e consulta quando ele conclui a edição.
for (const input of [latitudeInput, longitudeInput]) {
    input.addEventListener("input", clearMunicipality);
    input.addEventListener("change", lookupMunicipality);
}

// Equipe
fiscalSearch.addEventListener("input", renderSearchResults);
fiscalSearch.addEventListener("keydown", addFirstResult);
responsibleSelect.addEventListener("change", changeResponsible);
updateTeam();

// Ação de inspeção. As sugestões são lidas depois de a equipe ser montada.
restoreActionSuggestions();
actionCodeInput.addEventListener("input", changeActionCode);
verifyActionButton.addEventListener("click", verifyAction);
// Só Esc e Cancelar disparam estes eventos; o fechamento pelo script, não.
actionLoadingDialog.addEventListener("cancel", cancelActionLookup);
cancelActionLookupButton.addEventListener("click", cancelActionLookup);
showInitialActionState();

// Confirmação
eventForm.addEventListener("submit", reviewBeforeSubmit);
backToReviewButton.addEventListener("click", () => confirmationDialog.close());
confirmSubmitButton.addEventListener("click", confirmSubmit);

// Erro devolvido pelo servidor: leva o foco à mensagem e recompõe o município, se faltar.
if (formError) {
    formError.focus();
    if (!municipalityInput.value) lookupMunicipality();
}
