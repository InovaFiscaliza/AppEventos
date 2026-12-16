"""Rotas do menu Cadastro: evento, teste e etiquetagem, incidente e emissão suspeita."""

import logging
from base64 import b64encode
from contextlib import closing
from datetime import datetime
from posixpath import dirname, relpath
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from psycopg import Error

from src.modules.arts.label_identity import LabelIdentity
from src.modules.arts.models import ArtError
from src.modules.events.action_receipt import ActionReceipt
from src.modules.events.event_access import EventAccess
from src.modules.events.event_group_registration import EventGroupRegistration
from src.modules.events.event_registration import EventRegistration
from src.modules.events.models import (
    DEFAULT_ROLE,
    MAX_NAME_LENGTH,
    EventFormData,
    EventGroupFormData,
    RegistrationError,
)
from src.modules.events.team_suggestion import TeamSuggestion
from src.modules.fiscais.fiscal_handler import FiscalHandler
from src.modules.session.user_session import UserSession
from src.modules.tagging.models import (
    MAX_BATCH_CODE_LENGTH,
    TaggingError,
    TaggingFormData,
)
from src.modules.tagging.tagging_handler import TaggingHandler
from src.modules.tagging.tagging_registration import TaggingRegistration
from src.utils import efiscaliza_api
from src.web.forms.event_form import (
    event_form_context,
    event_form_data,
    recover_action,
)
from src.web.forms.label_images import read_label_images
from src.web.forms.tagging_form import (
    TIMEZONE,
    chosen_entity_id,
    entity_json,
    responsible_json,
    tagging_form_context,
    tagging_form_data,
)
from src.web.layout.work_event import work_event_context, work_event_data
from src.web.rendering import render_page

logger = logging.getLogger(__name__)
# Depends(...) roda antes de toda rota deste roteador: confere a identidade
# enviada pelo NGINX e atualiza a sessão (fiscal_id, perfil, etc.).
router = APIRouter(dependencies=[Depends(UserSession().sync)])
# Arquivos de etiqueta enviados com os formulários, pelo nome do campo.
LabelImages = Annotated[dict[str, bytes], Depends(read_label_images)]


@router.get("/cadastro", response_class=HTMLResponse, name="registration")
def show_registration_menu(request: Request) -> HTMLResponse:
    """Exibe o menu de cadastro com os tipos de registro.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse: Menu de cadastro sem tipo selecionado.
    """
    return render_page(request, "registration/layout.html", {"registration_type": ""})


# --- Evento e grupo de eventos ---

# Contexto de event_gate.html para quem não pode cadastrar.
_DENIED = {"registration_type": "evento", "creation_denied": True}


@router.get("/cadastro/evento", response_class=HTMLResponse, name="registration_event")
def choose_event_registration(request: Request) -> HTMLResponse:
    """Pergunta se o cadastro é de um evento ou de um grupo de eventos.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse: Escolha do cadastro ou, para quem não pode cadastrar, a
            explicação com status 401 ou 403.

    Raises:
        HTTPException: Com status 503 se as permissões não puderem ser lidas.
    """
    if status := _event_creation_status(request):
        return render_page(
            request, "registration/event_gate.html", _DENIED, status_code=status
        )
    notice = request.session.pop("notice", None)
    return render_page(
        request,
        "registration/event_choice.html",
        {"registration_type": "evento", "notice": notice},
    )


@router.get(
    "/cadastro/grupo-de-eventos", response_class=HTMLResponse, name="new_event_group"
)
def new_event_group(request: Request) -> HTMLResponse:
    """Exibe o formulário de criação de um grupo de eventos.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse: Formulário vazio ou, para quem não pode cadastrar, a
            explicação com status 401 ou 403.

    Raises:
        HTTPException: Com status 503 se as permissões não puderem ser lidas.
    """
    if status := _event_creation_status(request):
        return render_page(
            request, "registration/event_gate.html", _DENIED, status_code=status
        )
    return render_page(
        request,
        "registration/event_group_reg.html",
        {
            "registration_type": "evento",
            "form": EventGroupFormData(),
        },
    )


@router.post("/cadastro/grupo-de-eventos", response_model=None, name="save_event_group")
def save_event_group(
    request: Request,
    data: Annotated[EventGroupFormData, Form()],
    images: LabelImages,
) -> HTMLResponse | RedirectResponse:
    """Valida e grava um grupo de eventos.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        data (EventGroupFormData): Campos enviados pelo formulário.
        images (dict[str, bytes]): Arquivos das etiquetas.

    Returns:
        HTMLResponse | RedirectResponse: Formulário com os valores e o erro
            encontrado, ou redirecionamento à escolha do cadastro, que exibe o
            aviso de sucesso. Sem permissão, a explicação com status 401 ou 403.

    Raises:
        HTTPException: Com status 503 se as permissões não puderem ser lidas.
    """
    if status := _event_creation_status(request):
        return render_page(
            request, "registration/event_gate.html", _DENIED, status_code=status
        )
    try:
        group = EventGroupRegistration().register(data, images)
    except RegistrationError as error:
        return render_page(
            request,
            "registration/event_group_reg.html",
            {
                "registration_type": "evento",
                "form": data,
                "error": str(error),
            },
            status_code=503 if error.unavailable else 400,
        )
    request.session["notice"] = {
        "kind": "sucesso",
        "title": "Grupo cadastrado",
        "text": f"{group.name} já pode ser escolhido no cadastro dos eventos dele.",
    }
    # Relativo ao endereço do POST: funciona também atrás do proxy.
    return RedirectResponse("evento", status_code=303)


@router.get("/eventos/novo", response_class=HTMLResponse, name="new_event")
def new_event(request: Request) -> HTMLResponse:
    """Exibe o formulário de criação de evento.

    Args:
        request (Request): Requisição usada para renderizar o template.

    Returns:
        HTMLResponse: Formulário com os fiscais cadastrados ou, para quem não
            pode cadastrar, a explicação com status 401 ou 403.

    Raises:
        HTTPException: Com status 503 se o banco falhar.
    """
    if status := _event_creation_status(request):
        return render_page(
            request, "registration/event_gate.html", _DENIED, status_code=status
        )
    form = event_form_data()
    if form is None:
        raise HTTPException(503, "Não foi possível carregar o formulário.")
    context = _event_registration_context(request, form, {})
    return render_page(request, "registration/event_reg.html", context)


@router.get("/eventos/municipio", name="lookup_municipality")
def lookup_municipality(
    latitude: float = Query(ge=-90, le=90),
    longitude: float = Query(ge=-180, le=180),
) -> dict[str, int | str] | None:
    """Consulta o município cadastrado para o ponto informado.

    Args:
        latitude (float): Latitude em graus decimais, de -90 a 90.
        longitude (float): Longitude em graus decimais, de -180 a 180.

    Returns:
        dict[str, int | str] | None: `code` (IBGE), `name` e `state` (UF) de uma
            correspondência única, ou None quando o ponto não puder ser
            associado a um município.

    Raises:
        HTTPException: Com status 503 se a consulta ao Ibama falhar.
    """
    try:
        return EventRegistration().identify_municipality(latitude, longitude)
    except RuntimeError as error:
        raise HTTPException(503, "Consulta de município indisponível.") from error


@router.get("/eventos/acao-fiscalizacao", name="lookup_inspection_action")
def lookup_inspection_action(
    request: Request,
    code: int = Query(ge=1, le=2_147_483_647),
    event_id: int | None = Query(None, ge=1, le=2_147_483_647),
) -> dict:
    """Valida o código da ação e sugere os dados do evento.

    Args:
        request (Request): Requisição usada para identificar o fiscal da sessão.
        code (int): Código numérico informado no formulário.
        event_id (int | None): Evento em edição, que pode manter a própria ação.

    Returns:
        dict: Identificador textual, comprovante da consulta, nome, datas, IDs
            locais sugeridos, nomes dos fiscais ainda não cadastrados e indicação
            de fiscais da ação que ficaram de fora.

    Raises:
        HTTPException: Com status 409 se a ação já pertencer a outro evento,
            com `message` e `query_url` (consulta desse evento) em `detail`;
            404 se ela não existir ou 503 se a integração ou o banco falhar.
    """
    try:
        # A ação já cadastrada é recusada sem depender do eFiscaliza.
        duplicate, duplicate_id = EventRegistration().describe_registered_action(
            code, event_id
        )
    except Error as error:
        raise HTTPException(
            503, "Não foi possível consultar a ação no banco de dados."
        ) from error
    if duplicate:
        raise HTTPException(
            409,
            {
                "message": duplicate,
                "query_url": relpath(
                    request.app.url_path_for(
                        "query_event_detail", event_id=duplicate_id
                    ),
                    start=dirname(request.scope["route"].path),
                ),
            },
        )
    try:
        action = efiscaliza_api.fetch_action(code)
        if action is None:
            raise HTTPException(
                404, "Nenhuma ação de inspeção encontrada para esse código."
            )
        with closing(FiscalHandler()) as handler:
            fiscais = handler.list_fiscais_for_event()
        team = TeamSuggestion().suggest(action, fiscais)
    except (Error, RuntimeError) as error:
        raise HTTPException(
            503, "Não foi possível consultar a ação no eFiscaliza."
        ) from error
    return {
        "identifier": action.identifier,
        "receipt": ActionReceipt().issue(
            code, action.identifier, request.session.get("fiscal_id")
        ),
        "name": action.name[:MAX_NAME_LENGTH],
        # Formato ISO, o mesmo aceito pelos campos de data do formulário.
        "start_date": action.start_date.isoformat() if action.start_date else None,
        "end_date": action.end_date.isoformat() if action.end_date else None,
        "responsible": team.responsible_id,
        "participants": list(team.participant_ids),
        # Fiscais sem cadastro local, gravados só quando o evento for salvo.
        "new_responsible": team.new_responsible,
        "new_participants": list(team.new_participants),
        # Homônimos locais e ações com vários responsáveis ficam para o usuário.
        "incomplete_team": team.is_incomplete,
    }


@router.post("/eventos/novo", name="save_event", response_model=None)
def save_event(
    request: Request, data: Annotated[EventFormData, Form()], images: LabelImages
) -> HTMLResponse | RedirectResponse:
    """Valida e grava o evento e os vínculos da equipe de fiscalização.

    Só o modo Administrador ou Desenvolvedor cadastra, e a permissão é conferida
    de novo aqui. O evento e a equipe são gravados em uma única transação.

    Args:
        request (Request): Requisição usada para renderizar erros no formulário.
        data (EventFormData): Campos enviados pelo formulário.
        images (dict[str, bytes]): Arquivos das etiquetas.

    Returns:
        HTMLResponse | RedirectResponse: Formulário com os valores e o erro
            encontrado, ou redirecionamento à página inicial, que exibe o
            aviso de sucesso. O evento criado passa a ser o de trabalho quando
            o usuário puder registrar nele. Sem permissão, a explicação com
            status 401 ou 403.

    Raises:
        HTTPException: Com status 503 se as permissões não puderem ser lidas.
    """
    if status := _event_creation_status(request):
        return render_page(
            request, "registration/event_gate.html", _DENIED, status_code=status
        )
    fiscal_id = request.session["fiscal_id"]
    try:
        event_id = EventRegistration().register(data, fiscal_id, images)
    except RegistrationError as error:
        values = {
            **data.model_dump(),
            "label_data": data,
            **recover_action(data, fiscal_id),
            "name": data.name.strip(),
            "municipality": error.municipality,
            "error": str(error),
        }
        context = _event_registration_context(request, event_form_data(), values)
        return render_page(
            request,
            "registration/event_reg.html",
            context,
            status_code=503 if error.unavailable else 400,
        )
    except (Error, RuntimeError):
        logger.exception("Falha inesperada no cadastro de evento.")
        values = {
            **data.model_dump(),
            "label_data": data,
            **recover_action(data, fiscal_id),
            "error": "Não foi possível concluir o cadastro. Tente novamente.",
        }
        context = _event_registration_context(request, event_form_data(), values)
        return render_page(
            request, "registration/event_reg.html", context, status_code=503
        )

    _select_new_event(request, fiscal_id, event_id)
    request.session["notice"] = {
        "kind": "sucesso",
        "title": "Evento cadastrado",
        "text": f"{data.name.strip()} foi cadastrado com sucesso.",
        "offer_new": True,
    }
    # /eventos/novo fica um nível abaixo da raiz pública.
    return RedirectResponse(url="../", status_code=303)


@router.post(
    "/cadastro/etiquetas/previa", response_class=HTMLResponse, name="preview_label"
)
def preview_label(
    request: Request,
    images: LabelImages,
    identity: Annotated[str, Form(max_length=10_000)] = "",
    code: Annotated[str, Form(max_length=MAX_BATCH_CODE_LENGTH)] = "",
    number: Annotated[str, Form(pattern=r"^[0-9]{1,10}$")] = "00001",
    is_forbidden: Annotated[bool, Form()] = False,
) -> HTMLResponse:
    """Desenha uma etiqueta com a aparência escolhida, sem gravar nada.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        images (dict[str, bytes]): Arquivo da etiqueta, em `image`.
        identity (str): Aparência em JSON (LabelIdentity).
        code (str): Prefixo da faixa.
        number (str): Número mostrado na etiqueta.
        is_forbidden (bool): Se a etiqueta é de uso não permitido.

    Returns:
        HTMLResponse: O SVG da etiqueta, com a arte enviada embutida.

    Raises:
        HTTPException: Com status 401 ou 403 para quem não cadastra etiquetas, 400
            se a aparência for recusada ou 503 se as permissões não puderem ser
            lidas.
    """
    if status := _event_creation_status(request):
        raise HTTPException(status, "Só administradores desenham etiquetas.")
    try:
        art = LabelIdentity.parse(identity).build_art(images.get("image", b""))
    except ArtError as error:
        raise HTTPException(400, str(error)) from error
    encoded = b64encode(art.content).decode() if art and art.content else ""
    return render_page(
        request,
        "forms/label_preview.html",
        {
            "code": " ".join(code.split()),
            "number": number,
            "is_forbidden": is_forbidden,
            "art": art,
            "art_url": f"data:image/png;base64,{encoded}",
        },
    )


def _event_creation_status(request: Request) -> int | None:
    """Coleta: confere se o usuário da sessão pode cadastrar eventos.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        int | None: None se puder; 401 sem identidade ou 403 fora dos modos
            Administrador e Desenvolvedor.

    Raises:
        HTTPException: Com status 503 se o banco falhar.
    """
    if request.session.get("fiscal_id") is None:
        return 401
    permissions = UserSession().fetch_permissions(request)
    if permissions is None:
        raise HTTPException(503, "Não foi possível consultar suas permissões.")
    return None if permissions.can_create_event() else 403


def _event_registration_context(
    request: Request, form: dict | None, values: dict
) -> dict:
    """Manipulação: monta o contexto da página de cadastro de evento.

    Não lê o banco nem renderiza: recebe o que a rota já coletou.

    Args:
        request (Request): Requisição da rota, para os endereços de consulta.
        form (dict | None): Resultado de event_form_data; None numa página de
            erro em que o banco também falhou.
        values (dict): Valores dos campos e `error`; vazio num formulário novo.

    Returns:
        dict: Contexto de registration/event_reg.html.
    """
    return {
        "registration_type": "evento",  # marca a opção ativa no menu
        # O seletor do cabeçalho fica travado: o evento ainda não existe.
        "event_selector_label": "Novo evento",
        **event_form_context(request, form),
        **values,
    }


def _select_new_event(request: Request, fiscal_id: int, event_id: int) -> None:
    """Torna o evento recém-criado o evento de trabalho, se permitido.

    O cadastro já foi gravado, por isso uma falha na consulta apenas mantém a
    seleção anterior.

    Args:
        request (Request): Requisição com a sessão do fiscal.
        fiscal_id (int): Fiscal da sessão.
        event_id (int): Evento cadastrado.

    Returns:
        None.
    """
    try:
        permissions = EventAccess().fetch(
            fiscal_id, request.session.get("active_role", DEFAULT_ROLE)
        )
    except Error:
        logger.exception("Falha ao selecionar o evento cadastrado.")
        return
    if permissions.can_register(event_id):
        request.session["event_id"] = event_id


# --- Teste e etiquetagem ---


@router.get(
    "/cadastro/teste-e-etiquetagem",
    response_class=HTMLResponse,
    name="registration_tagging",
)
def show_tagging_form(
    request: Request, entity_id: int | None = Query(None, ge=1, le=2_147_483_647)
) -> HTMLResponse:
    """Exibe o formulário de teste e etiquetagem do evento de trabalho.

    Sem evento de trabalho, a página pede que o usuário escolha um.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        entity_id (int | None): Entidade já preenchida, a do teste anterior.

    Returns:
        HTMLResponse: Menu de cadastro com o formulário ou a escolha do evento.
    """
    notice = request.session.pop("notice", None)
    data = TaggingFormData(entity_id=str(entity_id or ""))
    events = work_event_data(request)
    work_event = work_event_context(events, request.session.get("event_id"))
    form = None
    if work_event["work_event"]:
        form = tagging_form_data(work_event["work_event"]["ID_EVENTO"], entity_id)
    context = _tagging_registration_context(
        data, request.session.get("fiscal_id"), work_event, form, notice
    )
    return render_page(request, "registration/tagging_reg.html", context)


@router.post("/cadastro/teste-e-etiquetagem", response_model=None, name="save_tagging")
def save_tagging(
    request: Request, data: Annotated[TaggingFormData, Form()]
) -> HTMLResponse | RedirectResponse:
    """Valida e grava o teste no evento de trabalho.

    Só quem pode registrar no evento (equipe, coordenador ou modo admin)
    chega até aqui com um evento de trabalho; os demais voltam à escolha do evento.
    A mesma leitura do banco serve para validar e, se houver erro, para
    reapresentar o formulário.

    Args:
        request (Request): Requisição com a sessão fiscal.
        data (TaggingFormData): Campos enviados pelo formulário.

    Returns:
        HTMLResponse | RedirectResponse: Formulário com o erro, ou
            redirecionamento a um formulário novo, já com a mesma entidade,
            e o aviso de sucesso.
    """
    notice = request.session.pop("notice", None)
    fiscal_id = request.session.get("fiscal_id")
    events = work_event_data(request)
    work_event = work_event_context(events, request.session.get("event_id"))
    if fiscal_id is None or not work_event["work_event"]:
        context = _tagging_registration_context(
            data,
            fiscal_id,
            work_event,
            None,
            notice,
            error="Escolha o evento de trabalho para registrar.",
        )
        return render_page(
            request, "registration/tagging_reg.html", context, status_code=403
        )
    event_id = work_event["work_event"]["ID_EVENTO"]
    form = tagging_form_data(event_id, chosen_entity_id(data))
    if form is None:
        context = _tagging_registration_context(
            data, fiscal_id, work_event, form, notice
        )
        return render_page(
            request, "registration/tagging_reg.html", context, status_code=503
        )
    team = [fiscal["ID_FISCAL"] for fiscal in form["team"]]
    try:
        _, entity_id = TaggingRegistration().register(
            data, event_id, team, form["options"]
        )
    except TaggingError as error:
        context = _tagging_registration_context(
            data, fiscal_id, work_event, form, notice, error=str(error)
        )
        return render_page(
            request,
            "registration/tagging_reg.html",
            context,
            status_code=503 if error.unavailable else 400,
        )

    request.session["notice"] = {
        "kind": "sucesso",
        "title": "Teste cadastrado",
        "text": "O teste e etiquetagem foi gravado. Preencha o próximo.",
    }
    # O próximo teste já vem com a mesma entidade (vários equipamentos do mesmo dono).
    # Relativo ao endereço do POST: funciona também atrás do proxy.
    return RedirectResponse(
        f"teste-e-etiquetagem?entity_id={entity_id}", status_code=303
    )


@router.get("/cadastro/teste-e-etiquetagem/entidades", name="lookup_entities")
def lookup_entities(request: Request, q: str = Query("", max_length=200)) -> list[dict]:
    """Procura entidades já cadastradas pelo nome ou CPF/CNPJ.

    Args:
        request (Request): Requisição com o fiscal da sessão.
        q (str): Texto digitado; menos de 2 caracteres não busca.

    Returns:
        list[dict]: Até 10 entidades com `id`, `profile`, `name` e `document`.

    Raises:
        HTTPException: Com status 401 sem identidade ou 503 se o banco falhar.
    """
    if request.session.get("fiscal_id") is None:
        raise HTTPException(401, "Sua identidade não foi reconhecida.")
    term = q.strip()
    if len(term) < 2:
        return []
    try:
        with closing(TaggingHandler()) as handler:
            rows = handler.find_entities(term)
    except Error as error:
        raise HTTPException(503, "Não foi possível consultar as entidades.") from error
    return [entity_json(row) for row in rows]


@router.get("/cadastro/teste-e-etiquetagem/responsaveis", name="lookup_responsibles")
def lookup_responsibles(
    request: Request,
    event_id: int = Query(ge=1, le=2_147_483_647),
    entity_id: int = Query(ge=1, le=2_147_483_647),
) -> list[dict]:
    """Lista quem já representa a entidade no evento.

    Usado quando o fiscal escolhe uma entidade na busca: os responsáveis já
    vinculados valem para o teste e não precisam ser informados de novo.

    Args:
        request (Request): Requisição com o fiscal da sessão.
        event_id (int): Evento do teste.
        entity_id (int): Entidade escolhida.

    Returns:
        list[dict]: Responsáveis com `id`, `name`, `document`, `foreign`,
            `phone` e `email`.

    Raises:
        HTTPException: Com status 401 sem identidade ou 503 se o banco falhar.
    """
    if request.session.get("fiscal_id") is None:
        raise HTTPException(401, "Sua identidade não foi reconhecida.")
    try:
        with closing(TaggingHandler()) as handler:
            rows = handler.list_responsibles(event_id, entity_id)
    except Error as error:
        raise HTTPException(
            503, "Não foi possível consultar os responsáveis."
        ) from error
    return [responsible_json(row) for row in rows]


@router.get(
    "/cadastro/teste-e-etiquetagem/responsaveis/busca", name="search_responsibles"
)
def search_responsibles(
    request: Request, q: str = Query("", max_length=200)
) -> list[dict]:
    """Procura pessoas já cadastradas pelo nome ou CPF/passaporte.

    Qualquer pessoa pode representar a entidade: não se limita às já
    vinculadas a ela (essas vêm de lookup_responsibles).

    Args:
        request (Request): Requisição com o fiscal da sessão.
        q (str): Texto digitado; menos de 2 caracteres não busca.

    Returns:
        list[dict]: Até 10 pessoas no formato de responsible_json.

    Raises:
        HTTPException: Com status 401 sem identidade ou 503 se o banco falhar.
    """
    if request.session.get("fiscal_id") is None:
        raise HTTPException(401, "Sua identidade não foi reconhecida.")
    term = q.strip()
    if len(term) < 2:
        return []
    try:
        with closing(TaggingHandler()) as handler:
            rows = handler.find_responsibles(term)
    except Error as error:
        raise HTTPException(
            503, "Não foi possível consultar os responsáveis."
        ) from error
    return [responsible_json(row) for row in rows]


@router.get("/cadastro/teste-e-etiquetagem/etiquetas-usadas", name="lookup_used_labels")
def lookup_used_labels(
    request: Request,
    event_id: int = Query(ge=1, le=2_147_483_647),
    first: int = Query(ge=0, le=2_147_483_647),
    count: int = Query(ge=1, le=100_000),
    test_id: int | None = Query(None, ge=1, le=2_147_483_647),
) -> list[dict]:
    """Lista as etiquetas de uma faixa que já estão em outros testes.

    Usado quando o fiscal adiciona uma faixa de etiquetas: as repetidas ficam
    em vermelho e impedem o envio. Só contam os lotes que servem ao evento, e
    o servidor confere de novo ao gravar.

    Args:
        request (Request): Requisição com o fiscal da sessão.
        event_id (int): Evento do teste.
        first (int): Número da primeira etiqueta da faixa.
        count (int): Quantas etiquetas seguem a partir da primeira.
        test_id (int | None): Teste em edição, cujas etiquetas não contam.

    Returns:
        list[dict]: Etiquetas repetidas com `code` (como gravada) e `test_id`.

    Raises:
        HTTPException: Com status 401 sem identidade ou 503 se o banco falhar.
    """
    if request.session.get("fiscal_id") is None:
        raise HTTPException(401, "Sua identidade não foi reconhecida.")
    try:
        with closing(TaggingHandler()) as handler:
            rows = TaggingRegistration.find_used_labels(
                list(range(first, first + count)),
                handler.list_label_batches(event_id),
                handler,
                test_id,
            )
    except Error as error:
        raise HTTPException(503, "Não foi possível consultar as etiquetas.") from error
    return [
        {"code": row["CO_ETIQUETA"], "test_id": row["ID_TESTE_ETIQUETAGEM"]}
        for row in rows
    ]


def _tagging_registration_context(
    data: TaggingFormData,
    fiscal_id: int | None,
    work_event: dict,
    form: dict | None,
    notice: dict | None,
    *,
    error: str | None = None,
) -> dict:
    """Manipulação: monta o contexto da página de cadastro do teste.

    Não lê o banco, não altera a sessão e não renderiza: recebe o que a rota
    já coletou.

    Args:
        data (TaggingFormData): Valores a reapresentar (vazios num formulário novo).
        fiscal_id (int | None): Fiscal da sessão.
        work_event (dict): Resultado de work_event_context.
        form (dict | None): Resultado de tagging_form_data; None se o banco
            falhou ou se não há evento de trabalho.
        notice (dict | None): Aviso retirado da sessão.
        error (str | None): Mensagem de erro, se houver.

    Returns:
        dict: Contexto de registration/tagging_reg.html.
    """
    context = {
        "registration_type": "teste-e-etiquetagem",  # marca a opção ativa no menu
        "needs_work_event": True,  # inclui o quadro do evento de trabalho
        "return_route": "registration_tagging",  # para onde voltar ao escolher o evento
        **work_event,  # work_event e work_events
        "form": data,
        "error": error,
        "opened_at": _opened_at(data),
        "notice": notice,
    }
    if work_event["work_event"]:
        context.update(tagging_form_context(form, data, fiscal_id))
    return context


def _opened_at(data: TaggingFormData) -> datetime:
    """Manipulação: horário de abertura do formulário, no fuso de Brasília.

    Args:
        data (TaggingFormData): Valores do formulário.

    Returns:
        datetime: O horário enviado, ao reapresentar com erro; senão, agora.
    """
    if data.opened_at:
        try:
            return datetime.fromisoformat(data.opened_at).astimezone(TIMEZONE)
        except ValueError:
            pass
    return datetime.now(TIMEZONE)


# --- Incidente ---


@router.get(
    "/cadastro/incidente", response_class=HTMLResponse, name="registration_issue"
)
def show_issue_form(request: Request) -> HTMLResponse:
    """Exibe o cadastro de incidente no evento de trabalho.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse: Menu de cadastro com o evento de trabalho ou a escolha dele.
    """
    events = work_event_data(request)
    work_event = work_event_context(events, request.session.get("event_id"))
    context = {
        "registration_type": "incidente",
        "needs_work_event": True,
        "return_route": "registration_issue",
        **work_event,
    }
    return render_page(request, "registration/issue_reg.html", context)


# --- Emissão suspeita ---


@router.get(
    "/cadastro/emissao-suspeita",
    response_class=HTMLResponse,
    name="registration_suspicious_emission",
)
def show_emission_form(request: Request) -> HTMLResponse:
    """Exibe o cadastro de emissão suspeita no evento de trabalho.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse: Menu de cadastro com o evento de trabalho ou a escolha dele.
    """
    events = work_event_data(request)
    work_event = work_event_context(events, request.session.get("event_id"))
    context = {
        "registration_type": "emissao-suspeita",
        "needs_work_event": True,
        "return_route": "registration_suspicious_emission",
        **work_event,
    }
    return render_page(request, "registration/emission_reg.html", context)
