"""Rotas da UTE: leitura do ato, cadastro, consulta, edição e exclusão."""

from decimal import Decimal, InvalidOperation
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Path, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from src.modules.common.models import MAX_INTEGER
from src.modules.session.user_session import UserSession
from src.modules.utes.act_reader import ActReading
from src.modules.utes.models import GROUP_SCOPE, UteError, UteFormData
from src.modules.utes.ute_matching import find_authorized
from src.modules.utes.ute_registration import UteRegistration
from src.web.common.record_form import chosen_entity_id
from src.web.layout.rendering import render_page
from src.web.layout.work_event import (
    can_coordinate,
    query_event_context,
    work_event_context,
    work_event_data,
)
from src.web.utes.ute_views import (
    authorized_items,
    event_utes,
    new_ute_values,
    number_text,
    ute_form_context,
    ute_form_data,
    ute_form_values,
    ute_items,
    ute_records,
)

# Depends(...) roda antes de toda rota deste roteador: confere a identidade
# enviada pelo NGINX e atualiza a sessão (fiscal_id, perfil, etc.).
router = APIRouter(dependencies=[Depends(UserSession().sync)])

UteId = Annotated[int, Path(ge=1, le=MAX_INTEGER)]
_FORM_PAGE = "utes/ute_reg.html"
_DETAIL_PAGE = "utes/ute_query_detail.html"


# --- Cadastro ---


@router.get("/cadastro/ute", response_class=HTMLResponse, name="registration_ute")
def show_ute_form(request: Request) -> HTMLResponse:
    """Exibe o cadastro de UTE no evento de trabalho.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse: Formulário vazio ou a escolha do evento.
    """
    context = _registration_context(request)
    if context["work_event"]:
        event_id = context["work_event"]["ID_EVENTO"]
        context.update(_form_context(request, event_id, new_ute_values()))
    return render_page(request, _FORM_PAGE, context)


@router.post("/cadastro/ute/leitura", response_class=HTMLResponse, name="read_ute_act")
def read_ute_act(
    request: Request, act_url: Annotated[str, Form()] = ""
) -> HTMLResponse:
    """Lê o ato no SEI e devolve o formulário preenchido, sem gravar nada.

    Args:
        request (Request): Requisição com a sessão fiscal.
        act_url (str): Endereço do ato.

    Returns:
        HTMLResponse: Formulário a conferir, ou vazio com o motivo da falha.

    Raises:
        HTTPException: Com status 403 sem evento de trabalho.
    """
    context, event_id = _required_work_event(request)
    try:
        reading = UteRegistration().read_act(act_url)
    except UteError as error:
        data = new_ute_values()
        # O link volta como foi digitado, para ser corrigido.
        data.act_url = act_url.strip()
        context.update(_form_context(request, event_id, data), read_error=str(error))
        return render_page(
            request, _FORM_PAGE, context, status_code=503 if error.unavailable else 400
        )
    context.update(_form_context(request, event_id, reading.data, reading))
    return render_page(request, _FORM_PAGE, context)


@router.post("/cadastro/ute", response_model=None, name="save_ute")
def save_ute(
    request: Request, data: Annotated[UteFormData, Form()]
) -> HTMLResponse | RedirectResponse:
    """Valida e grava a UTE conferida pelo usuário.

    Args:
        request (Request): Requisição com a sessão fiscal.
        data (UteFormData): Campos enviados pelo formulário.

    Returns:
        HTMLResponse | RedirectResponse: Formulário com o erro, ou a UTE
            gravada com o aviso de sucesso.

    Raises:
        HTTPException: Com status 403 sem evento de trabalho ou se a UTE for do
            grupo e o usuário não coordenar o evento, ou 503 se o formulário
            não carregar.
    """
    context, event_id = _required_work_event(request)
    if data.scope == GROUP_SCOPE and not can_coordinate(request, event_id):
        raise HTTPException(
            403, "Só o coordenador do evento cadastra uma UTE para o grupo de eventos."
        )
    form = ute_form_data(event_id, chosen_entity_id(data))
    if form is None:
        raise HTTPException(503, "Não foi possível carregar o formulário.")
    try:
        ute_id = UteRegistration().register(
            data,
            form["event"],
            form["options"]["profiles"],
            request.session["fiscal_id"],
        )
    except UteError as error:
        can_use_group = can_coordinate(request, event_id)
        context.update(ute_form_context(form, data, can_use_group), error=str(error))
        return render_page(
            request, _FORM_PAGE, context, status_code=503 if error.unavailable else 400
        )
    request.session["notice"] = {
        "kind": "sucesso",
        "title": "UTE cadastrada",
        "text": "As frequências autorizadas já aparecem na consulta do evento.",
    }
    # Relativo ao endereço do POST: funciona também atrás do proxy.
    return RedirectResponse(f"../consulta/ute/{ute_id}", status_code=303)


# --- Consulta ---


@router.get("/consulta/ute", response_class=HTMLResponse, name="query_ute")
def show_ute_query(
    request: Request, frequency: Annotated[str, Query(max_length=20)] = ""
) -> HTMLResponse:
    """Lista as UTEs do evento de trabalho e procura quem usa uma frequência.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        frequency (str): Frequência em MHz a procurar, com vírgula ou ponto.

    Returns:
        HTMLResponse: Lista de UTEs ou escolha do evento.
    """
    context = _query_context(request)
    if context["work_event"]:
        rows = event_utes(context["work_event"]["ID_EVENTO"])
        if rows is None:
            context["form_unavailable"] = True
        else:
            context["utes"] = ute_items(rows)
            context["frequency"] = frequency.strip()
            if context["frequency"]:
                searched = _parse_frequency(context["frequency"])
                if searched is None:
                    context["search_error"] = "Informe a frequência em MHz."
                else:
                    context["searched"] = number_text(searched)
                    context["authorizations"] = authorized_items(
                        find_authorized(rows, searched)
                    )
    return render_page(request, "utes/ute_query.html", context)


@router.get(
    "/consulta/ute/{ute_id}", response_class=HTMLResponse, name="query_ute_detail"
)
def show_ute(request: Request, ute_id: UteId, edit: bool = False) -> HTMLResponse:
    """Mostra uma UTE que vale no evento de trabalho, em leitura ou em edição.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        ute_id (int): ID_UTE.
        edit (bool): Abre em edição. É ignorado para quem só consulta.

    Returns:
        HTMLResponse: Detalhe da UTE ou escolha do evento.

    Raises:
        HTTPException: Com status 403 se a edição não for permitida, 404 se a
            UTE não valer no evento de trabalho ou 503 se o banco falhar.
    """
    context = _query_context(request)
    if not context["work_event"]:
        return render_page(request, "utes/ute_query.html", context)
    event_id = context["work_event"]["ID_EVENTO"]
    ute = _load_ute(ute_id, event_id)
    context["ute"] = ute
    if edit and context["can_register"]:
        _require_editor(request, event_id, is_group=ute["is_group"])
        context["editing"] = True
        context.update(_form_context(request, event_id, ute_form_values(ute)))
        return render_page(request, _DETAIL_PAGE, context)
    context["records"] = ute_records(ute_id, event_id)
    if context["records"] is None:
        raise HTTPException(503, "Não foi possível consultar a UTE.")
    context["can_delete"] = can_coordinate(request, event_id)
    context["can_edit"] = context["can_delete"] or (
        context["can_register"] and not ute["is_group"]
    )
    return render_page(request, _DETAIL_PAGE, context)


@router.post("/consulta/ute/{ute_id}", response_model=None, name="save_query_ute")
def save_ute_changes(
    request: Request, ute_id: UteId, data: Annotated[UteFormData, Form()]
) -> HTMLResponse | RedirectResponse:
    """Valida e grava as alterações de uma UTE do evento de trabalho.

    Args:
        request (Request): Requisição com a sessão fiscal.
        ute_id (int): ID_UTE.
        data (UteFormData): Campos enviados pelo formulário.

    Returns:
        HTMLResponse | RedirectResponse: Formulário com o erro, ou a UTE em
            leitura com o aviso de sucesso.

    Raises:
        HTTPException: Com status 403 sem evento de trabalho ou se a UTE for, ou
            passar a ser, do grupo e o usuário não coordenar o evento; 404 se
            ela não valer no evento ou 503 se o banco falhar.
    """
    _, event_id = _required_work_event(request)
    ute = _load_ute(ute_id, event_id)
    _require_editor(
        request, event_id, is_group=ute["is_group"] or data.scope == GROUP_SCOPE
    )
    form = ute_form_data(event_id, chosen_entity_id(data))
    if form is None:
        raise HTTPException(503, "Não foi possível carregar o formulário.")
    try:
        UteRegistration().update(
            ute_id, data, form["event"], form["options"]["profiles"]
        )
    except UteError as error:
        context = _query_context(request)
        context.update(
            ute_form_context(form, data, can_coordinate(request, event_id)),
            ute=ute,
            editing=True,
            error=str(error),
        )
        return render_page(
            request,
            _DETAIL_PAGE,
            context,
            status_code=503 if error.unavailable else 400,
        )
    request.session["notice"] = {
        "kind": "sucesso",
        "title": "UTE atualizada",
        "text": "As alterações da UTE foram gravadas.",
    }
    # O POST fica no mesmo endereço do detalhe.
    return RedirectResponse(str(ute_id), status_code=303)


@router.post(
    "/consulta/ute/{ute_id}/excluir", response_model=None, name="delete_query_ute"
)
def delete_ute(request: Request, ute_id: UteId) -> RedirectResponse:
    """Exclui uma UTE do evento de trabalho.

    Args:
        request (Request): Requisição com a sessão fiscal.
        ute_id (int): ID_UTE.

    Returns:
        RedirectResponse: Lista de UTEs com o aviso.

    Raises:
        HTTPException: Com status 403 sem evento de trabalho ou para quem não o
            coordena, 404 se a UTE não valer nele, 409 se já tiver sido
            excluída ou estiver indicada em algum registro, ou 503 se o banco
            falhar.
    """
    _, event_id = _required_work_event(request)
    if not can_coordinate(request, event_id):
        raise HTTPException(403, "Só o coordenador do evento exclui uma UTE.")
    ute = _load_ute(ute_id, event_id)
    try:
        UteRegistration().delete(ute_id)
    except UteError as error:
        raise HTTPException(503 if error.unavailable else 409, str(error)) from error
    request.session["notice"] = {
        "kind": "sucesso",
        "title": "UTE excluída",
        "text": f"{ute['title']}, de {ute['NO_ENTIDADE']}, saiu do sistema.",
    }
    return RedirectResponse("../../ute", status_code=303)


# --- Partes comuns ---


def _registration_context(request: Request) -> dict:
    """Monta o contexto comum às telas de cadastro e retira o aviso da sessão.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        dict: Opção ativa no menu, evento de trabalho e aviso.
    """
    return {
        "registration_type": "ute",  # marca a opção ativa no menu
        "needs_work_event": True,  # inclui o quadro do evento de trabalho
        "return_route": "registration_ute",  # volta ao escolher o evento
        "notice": request.session.pop("notice", None),
        **work_event_context(work_event_data(request), request.session.get("event_id")),
    }


def _query_context(request: Request) -> dict:
    """Monta o contexto comum às telas de consulta e retira o aviso da sessão.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        dict: Opção ativa no menu, evento de trabalho e aviso.
    """
    return {
        "query_type": "ute",
        "return_route": "query_ute",
        "notice": request.session.pop("notice", None),
        **query_event_context(request),
    }


def _required_work_event(request: Request) -> tuple[dict, int]:
    """Exige um evento de trabalho, que já garante a permissão de registrar.

    Args:
        request (Request): Requisição com a sessão fiscal.

    Returns:
        tuple[dict, int]: Contexto de _registration_context e ID_EVENTO.

    Raises:
        HTTPException: Com status 403 sem evento de trabalho.
    """
    context = _registration_context(request)
    if not context["work_event"]:
        raise HTTPException(403, "Escolha o evento de trabalho para usar as UTEs.")
    return context, context["work_event"]["ID_EVENTO"]


def _require_editor(request: Request, event_id: int, *, is_group: bool) -> None:
    """Confere quem altera a UTE: a do grupo, só quem coordena o evento.

    Args:
        request (Request): Requisição com a sessão fiscal.
        event_id (int): Evento de trabalho, que já garante a equipe.
        is_group (bool): Se a UTE é ou passará a ser do grupo de eventos.

    Returns:
        None.

    Raises:
        HTTPException: Com status 403 se o usuário não puder alterá-la.
    """
    if is_group and not can_coordinate(request, event_id):
        raise HTTPException(
            403, "Só o coordenador do evento altera uma UTE do grupo de eventos."
        )


def _form_context(
    request: Request,
    event_id: int,
    data: UteFormData,
    reading: ActReading | None = None,
) -> dict:
    """Lê os dados do formulário e monta a parte dele no contexto.

    Args:
        request (Request): Requisição, para as permissões já consultadas.
        event_id (int): Evento de trabalho.
        data (UteFormData): Valores a exibir.
        reading (ActReading | None): Leitura que originou os valores.

    Returns:
        dict: Resultado de ute_form_context.
    """
    return ute_form_context(
        ute_form_data(event_id, chosen_entity_id(data)),
        data,
        can_coordinate(request, event_id),
        reading,
    )


def _load_ute(ute_id: int, event_id: int) -> dict:
    """Lê uma UTE e confere se ela vale no evento de trabalho.

    Args:
        ute_id (int): ID_UTE.
        event_id (int): Evento de trabalho.

    Returns:
        dict: UTE preparada por ute_items.

    Raises:
        HTTPException: Com status 404 se a UTE não existir ou for de outro
            evento, ou 503 se o banco falhar.
    """
    rows = event_utes(event_id)
    if rows is None:
        raise HTTPException(503, "Não foi possível consultar a UTE.")
    row = next((row for row in rows if row["ID_UTE"] == ute_id), None)
    if row is None:
        raise HTTPException(404, "UTE não encontrada no evento de trabalho.")
    return ute_items([row])[0]


def _parse_frequency(text: str) -> Decimal | None:
    """Converte a frequência procurada.

    Args:
        text (str): Valor digitado, com vírgula ou ponto decimal.

    Returns:
        Decimal | None: Frequência em MHz; None se não for um número positivo
            de tamanho plausível.
    """
    try:
        value = Decimal(text.replace(",", "."))
    except InvalidOperation:
        return None
    return value if value.is_finite() and 0 < value < 10_000_000 else None
