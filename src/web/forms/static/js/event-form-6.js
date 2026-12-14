/**
 * Formulário de evento, usado no cadastro e na consulta/edição.
 *
 * O arquivo é dividido em seções, na ordem em que o usuário costuma preencher:
 *
 * 1. Elementos da página: todas as referências ao HTML de forms/templates/event_form.html.
 * 2. Mapa: seleção do ponto no Leaflet, que preenche latitude e longitude.
 * 3. Município: consulta ao backend sempre que as coordenadas mudam.
 * 4. Equipe: responsável, busca de fiscais e campos ocultos da equipe. Os
 *    fiscais da ação ainda sem cadastro usam a chave `novo:<nome>` e são
 *    enviados pelo nome, para o servidor gravá-los com o evento.
 * 5. Ação de inspeção: verificação do código no eFiscaliza e sugestões de
 *    nome, datas e equipe a partir da ação.
 * 6. Confirmação: resumo exibido antes do envio.
 * 7. Grupo de eventos: campo que só aparece com a resposta Sim.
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
/** Editáveis à mão e preenchidos também pelo mapa. */
const latitudeInput = document.getElementById("latitude");
const longitudeInput = document.getElementById("longitude");

const inGroupSelect = document.getElementById("in_group");
const eventGroupField = document.getElementById("campo-grupo-evento");
const eventGroupSelect = document.getElementById("event_group_id");

// Mapa
const openMapButton = document.getElementById("abrir-mapa-evento");
const mapDialog = document.getElementById("dialog-mapa-evento");
const expandMapButton = document.getElementById("expandir-mapa-evento");
const scrollZoomCheckbox = document.getElementById("zoom-scroll-evento");
const cancelMapButton = document.getElementById("cancelar-mapa-evento");
const confirmMapButton = document.getElementById("confirmar-mapa-evento");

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

/** Centro e zoom iniciais: o Brasil inteiro. */
const INITIAL_MAP_VIEW = { center: [-14.2, -51.9], zoom: 4 };

/** Instância do Leaflet, criada na primeira abertura e reutilizada nas seguintes. */
let eventMap;
/** Marcador do Leaflet, reaproveitado a cada clique. */
let eventMarker;
/** Ponto clicado na abertura atual. Só vai para o formulário ao confirmar. */
let selectedPoint = null;

/** Cria o mapa e o marcador. Chamada com o diálogo já aberto, para o mapa ter dimensões. */
function createMap() {
    eventMap = L.map("mapa-evento", { scrollWheelZoom: scrollZoomCheckbox.checked })
        .setView(INITIAL_MAP_VIEW.center, INITIAL_MAP_VIEW.zoom);

    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 19,
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
    }).addTo(eventMap);

    eventMarker = L.marker([0, 0]);
    eventMap.on("click", ({ latlng }) => {
        // wrap() traz de volta longitudes de cliques além de ±180°.
        selectedPoint = latlng.wrap();
        eventMarker.setLatLng(selectedPoint).addTo(eventMap);
        confirmMapButton.disabled = false;
    });
}

/** Abre o mapa sem ponto selecionado. */
function openMapSelection() {
    mapDialog.showModal();
    if (!eventMap) createMap();

    selectedPoint = null;
    eventMarker.remove();
    confirmMapButton.disabled = true;
    // O Leaflet mede o contêiner; após abrir o diálogo, as dimensões mudaram.
    eventMap.invalidateSize();
}

/** Alterna entre o tamanho normal e o expandido do diálogo. */
function toggleMapSize() {
    const expanded = mapDialog.classList.toggle("evento-mapa-expandido");
    expandMapButton.textContent = expanded ? "Restaurar tamanho" : "Expandir mapa";
    eventMap?.invalidateSize();
}

/** Liga ou desliga o zoom pela roda do mouse, conforme a caixa de seleção. */
function applyScrollZoom() {
    if (!eventMap) return;
    if (scrollZoomCheckbox.checked) {
        eventMap.scrollWheelZoom.enable();
    } else {
        eventMap.scrollWheelZoom.disable();
    }
}

/** Copia o ponto para latitude e longitude, com a precisão gravada no banco, e consulta o município. */
function applyMapPoint() {
    if (!selectedPoint) return;

    latitudeInput.value = selectedPoint.lat.toFixed(6);
    longitudeInput.value = selectedPoint.lng.toFixed(6);
    mapDialog.close();
    lookupMunicipality();
}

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
 * @param {{text: string, label: string, className: string, onClick: () => void}} button
 *     Conteúdo, rótulo acessível, classe e ação do botão.
 * @returns {HTMLLIElement} Item pronto para inserir na lista.
 */
function createFiscalRow(key, { text, label, className, onClick }) {
    const item = createFiscalItem(key);
    const action = document.createElement("button");
    action.type = "button";
    action.className = `btn btn-secondary ${className}`;
    action.textContent = text;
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
            text: "+",
            label: `Adicionar ${fiscal.name}`,
            className: "fiscal-adicionar",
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
                text: "×",
                label: `Remover ${name}`,
                className: "fiscal-remover",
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
        teste: fields.namedItem("labeling_test").value === "1" ? "Sim" : "Não",
        observacao: fields.namedItem("notes").value.trim(),
    };
    // As etiquetas só existem no cadastro; label-fields-2.js desativa os blocos escondidos.
    if (document.getElementById("resumo-etiquetas-evento")) {
        values.etiquetas = [...eventForm.querySelectorAll(".etiquetas-bloco:not(:disabled)")]
            .map(summarizeLabels)
            .filter(Boolean)
            .join("; ");
    }
    for (const [key, value] of Object.entries(values)) {
        document.getElementById(`resumo-${key}-evento`).textContent = value || "Não informado";
    }
    updateSummaryMunicipality();
}

/**
 * Descreve as faixas de um bloco de etiquetas.
 * @param {HTMLFieldSetElement} block Bloco de forms/label_fields.html.
 * @returns {string} Ex.: "permitidas: RIO00001 a RIO02000", ou vazio sem faixas.
 */
function summarizeLabels(block) {
    const ranges = Array.from(block.querySelectorAll("tr[data-faixa]"), (row) => {
        const [code, first, last] = Array.from(row.querySelectorAll("input"), (input) => input.value);
        return last && last !== first ? `${code}${first} a ${code}${last}` : code + first;
    });
    return ranges.length ? `${block.dataset.titulo}: ${ranges.join(", ")}` : "";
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

/** Sincroniza o campo de grupo com a resposta do usuário. */
function toggleEventGroup() {
    const inGroup = inGroupSelect.value === "1";
    eventGroupField.hidden = !inGroup;
    eventGroupSelect.disabled = !inGroup;
    eventGroupSelect.required = inGroup;
}

// =============================================================================
// 8. Inicialização
// =============================================================================

// O seletor de grupo é inicializado antes do mapa e da equipe.
inGroupSelect.addEventListener("change", toggleEventGroup);
toggleEventGroup();

// Mapa. Sem o Leaflet (CDN fora do ar), o botão fica desabilitado.
openMapButton.disabled = !window.L;
openMapButton.addEventListener("click", openMapSelection);
expandMapButton.addEventListener("click", toggleMapSize);
scrollZoomCheckbox.addEventListener("change", applyScrollZoom);
cancelMapButton.addEventListener("click", () => mapDialog.close());
confirmMapButton.addEventListener("click", applyMapPoint);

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
