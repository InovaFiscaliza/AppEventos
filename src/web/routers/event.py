"""Cadastro de eventos e consultas de apoio ao formulário (município e ação)."""

import logging
from contextlib import closing
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from psycopg import Error

from src.modules.events.action_receipt import ActionReceipt
from src.modules.events.event_registration import EventRegistration
from src.modules.events.models import MAX_NAME_LENGTH, EventFormData, RegistrationError
from src.modules.events.team_suggestion import TeamSuggestion
from src.modules.fiscais.fiscal_handler import FiscalHandler
from src.modules.session.user_session import UserSession
from src.utils import efiscaliza_api, municipalities_api
from src.web.event_form import recover_action, render_event_form

logger = logging.getLogger(__name__)
router = APIRouter(dependencies=[Depends(UserSession().sync)])


@router.get("/eventos/novo", response_class=HTMLResponse, name="new_event")
@router.get("/cadastro/evento", response_class=HTMLResponse, name="registration_event")
def new_event(request: Request) -> HTMLResponse:
    """Exibe o formulário de criação de evento.

    Args:
        request (Request): Requisição usada para renderizar o template.

    Returns:
        HTMLResponse: Formulário com os fiscais cadastrados.
    """
    return render_event_form(request)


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
        return municipalities_api.identify_municipality(latitude, longitude)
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
        dict: Identificador textual, comprovante da consulta, nome, datas e IDs
            locais sugeridos e indicação de participantes não associados.

    Raises:
        HTTPException: Com status 409 se a ação já pertencer a outro evento,
            404 se ela não existir ou 503 se a integração ou o banco falhar.
    """
    try:
        # A ação já cadastrada é recusada sem depender do eFiscaliza.
        duplicate = EventRegistration().describe_registered_action(code, event_id)
    except Error as error:
        raise HTTPException(503, "Não foi possível consultar a ação no eFiscaliza.") from error
    if duplicate:
        raise HTTPException(409, duplicate)
    try:
        action = efiscaliza_api.fetch_action(code)
        if action is None:
            raise HTTPException(404, "Nenhuma ação de inspeção encontrada para esse código.")
        with closing(FiscalHandler()) as handler:
            fiscais = handler.list_fiscais_for_event()
        responsible, participants = TeamSuggestion().suggest(action, fiscais)
    except (Error, RuntimeError) as error:
        raise HTTPException(503, "Não foi possível consultar a ação no eFiscaliza.") from error
    return {
        "identifier": action.identifier,
        "receipt": ActionReceipt().issue(code, action.identifier, request.session.get("fiscal_id")),
        "name": action.name[:MAX_NAME_LENGTH],
        # Formato ISO, o mesmo aceito pelos campos de data do formulário.
        "start_date": action.start_date.isoformat() if action.start_date else None,
        "end_date": action.end_date.isoformat() if action.end_date else None,
        "responsible": responsible,
        "participants": participants,
        "incomplete_team": bool(action.responsible and responsible is None)
        or len(participants) < len(action.participants),
    }


@router.post("/eventos/novo", name="save_event", response_model=None)
@router.post("/cadastro/evento", name="save_registration_event", response_model=None)
def save_event(
    request: Request, data: Annotated[EventFormData, Form()]
) -> HTMLResponse | RedirectResponse:
    """Valida e grava o evento e os vínculos da equipe de fiscalização.

    Qualquer perfil pode cadastrar, desde que o usuário esteja identificado. O
    evento e a equipe são gravados em uma única transação.

    Args:
        request (Request): Requisição usada para renderizar erros no formulário.
        data (EventFormData): Campos enviados pelo formulário.

    Returns:
        HTMLResponse | RedirectResponse: Formulário com os valores e o erro
            encontrado, ou redirecionamento à página inicial, que exibe o
            aviso de sucesso.
    """
    fiscal_id = request.session.get("fiscal_id")
    if fiscal_id is None:
        context = {**data.model_dump(), "error": "Sua identidade não foi reconhecida."}
        return render_event_form(request, context, status_code=401)
    try:
        EventRegistration().register(data, fiscal_id)
    except RegistrationError as error:
        context = {
            **data.model_dump(),
            **recover_action(data, fiscal_id),
            "name": data.name.strip(),
            "municipality": error.municipality,
            "error": str(error),
        }
        return render_event_form(request, context, status_code=503 if error.unavailable else 400)
    except (Error, RuntimeError):
        logger.exception("Falha inesperada no cadastro de evento.")
        context = {
            **data.model_dump(),
            **recover_action(data, fiscal_id),
            "error": "Não foi possível concluir o cadastro. Tente novamente.",
        }
        return render_event_form(request, context, status_code=503)

    request.session["notice"] = {
        "kind": "sucesso",
        "title": "Evento cadastrado",
        "text": f"{data.name.strip()} foi cadastrado com sucesso.",
        "offer_new": True,
    }
    # Os dois endpoints de gravação ficam um nível abaixo da raiz pública.
    return RedirectResponse(url="../", status_code=303)
