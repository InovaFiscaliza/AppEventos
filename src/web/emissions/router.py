"""Rotas da emissão suspeita: cadastro, consulta e anexos.

A busca de entidades e de responsáveis usa as rotas da etiquetagem
(lookup_entities, lookup_responsibles e search_responsibles), chamadas pelos
painéis comuns de common/entity_fields.html.
"""

import logging
from contextlib import closing
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Path, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from psycopg import Error

from src.infra.db_handler import DbRow
from src.modules.emissions.emission_attachments import EmissionAttachments
from src.modules.emissions.emission_handler import EmissionHandler
from src.modules.emissions.emission_registration import EmissionRegistration
from src.modules.emissions.models import EmissionError, EmissionFormData
from src.modules.session.user_session import UserSession
from src.web.common.attachment_responses import (
    attachment_response,
    thumbnail_response,
)
from src.web.common.attachment_uploads import AttachmentUploads
from src.web.common.record_form import (
    TIMEZONE,
    attachment_items,
    chosen_entity_id,
    chosen_municipality_code,
)
from src.web.emissions.emission_form import (
    emission_form_context,
    emission_form_data,
    emission_form_values,
    emission_query_items,
)
from src.web.layout.rendering import render_page
from src.web.layout.work_event import work_event_context, work_event_data
from src.web.utes.ute_views import ute_comparison

logger = logging.getLogger(__name__)
# Depends(...) roda antes de toda rota deste roteador: confere a identidade
# enviada pelo NGINX e atualiza a sessão (fiscal_id, perfil, etc.).
router = APIRouter(dependencies=[Depends(UserSession().sync)])

EmissionId = Annotated[int, Path(ge=1, le=2_147_483_647)]


# --- Cadastro ---


@router.get(
    "/cadastro/emissao-suspeita",
    response_class=HTMLResponse,
    name="registration_suspicious_emission",
)
def show_emission_form(
    request: Request, entity_id: int | None = Query(None, ge=1, le=2_147_483_647)
) -> HTMLResponse:
    """Exibe o cadastro de emissão suspeita no evento de trabalho.

    Sem evento de trabalho, a página pede que o usuário escolha um.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        entity_id (int | None): Entidade já preenchida, se houver.

    Returns:
        HTMLResponse: Menu de cadastro com o formulário ou a escolha do evento.
    """
    notice = request.session.pop("notice", None)
    data = EmissionFormData(entity_id=str(entity_id or ""))
    events = work_event_data(request)
    work_event = work_event_context(events, request.session.get("event_id"))
    form = None
    if work_event["work_event"]:
        form = emission_form_data(work_event["work_event"]["ID_EVENTO"], entity_id)
    context = _emission_registration_context(
        data, request.session.get("fiscal_id"), work_event, form, notice
    )
    return render_page(request, "emissions/emission_reg.html", context)


@router.post(
    "/cadastro/emissao-suspeita", response_model=None, name="save_suspicious_emission"
)
def save_emission(
    request: Request,
    data: Annotated[EmissionFormData, Form()],
    uploads: AttachmentUploads,
) -> HTMLResponse | RedirectResponse:
    """Valida e grava a emissão no evento de trabalho.

    Só quem pode registrar no evento (equipe, coordenador ou modo admin)
    chega até aqui com um evento de trabalho; os demais voltam à escolha do
    evento. A mesma leitura do banco serve para validar e, se houver erro,
    para reapresentar o formulário.

    Args:
        request (Request): Requisição com a sessão fiscal.
        data (EmissionFormData): Campos enviados pelo formulário.
        uploads (list[AttachmentUpload]): Fotos, vídeos e documentos escolhidos.

    Returns:
        HTMLResponse | RedirectResponse: Formulário com o erro, ou
            redirecionamento a um formulário novo com o aviso de sucesso.
    """
    notice = request.session.pop("notice", None)
    fiscal_id = request.session.get("fiscal_id")
    events = work_event_data(request)
    work_event = work_event_context(events, request.session.get("event_id"))
    if fiscal_id is None or not work_event["work_event"]:
        context = _emission_registration_context(
            data,
            fiscal_id,
            work_event,
            None,
            notice,
            error="Escolha o evento de trabalho para registrar.",
        )
        return render_page(
            request, "emissions/emission_reg.html", context, status_code=403
        )
    event_id = work_event["work_event"]["ID_EVENTO"]
    form = emission_form_data(
        event_id,
        chosen_entity_id(data),
        chosen_municipality_code(data.municipality_ibge_code),
    )
    if form is None:
        context = _emission_registration_context(
            data, fiscal_id, work_event, form, notice
        )
        return render_page(
            request, "emissions/emission_reg.html", context, status_code=503
        )
    team = [fiscal["ID_FISCAL"] for fiscal in form["team"]]
    try:
        EmissionRegistration().register(
            data, event_id, team, form["options"], uploads, author_id=fiscal_id
        )
    except EmissionError as error:
        context = _emission_registration_context(
            data, fiscal_id, work_event, form, notice, error=str(error)
        )
        # O navegador não devolve os arquivos escolhidos: a tela pede de novo.
        context["lost_uploads"] = len(uploads)
        return render_page(
            request,
            "emissions/emission_reg.html",
            context,
            status_code=503 if error.unavailable else 400,
        )

    request.session["notice"] = {
        "kind": "sucesso",
        "title": "Emissão cadastrada",
        "text": "A emissão foi gravada e abriu um ticket. Preencha a próxima.",
    }
    # Diferente da etiquetagem, a próxima emissão não herda a entidade: cada
    # emissão encontrada em campo costuma ser de um emissor diferente.
    # Relativo ao endereço do POST: funciona também atrás do proxy.
    return RedirectResponse("emissao-suspeita", status_code=303)


def _emission_registration_context(
    data: EmissionFormData,
    fiscal_id: int | None,
    work_event: dict,
    form: dict | None,
    notice: dict | None,
    *,
    error: str | None = None,
) -> dict:
    """Manipulação: monta o contexto da página de cadastro da emissão.

    Não lê o banco, não altera a sessão e não renderiza: recebe o que a rota
    já coletou.

    Args:
        data (EmissionFormData): Valores a reapresentar (vazios num formulário novo).
        fiscal_id (int | None): Fiscal da sessão.
        work_event (dict): Resultado de work_event_context.
        form (dict | None): Resultado de emission_form_data; None se o banco
            falhou ou se não há evento de trabalho.
        notice (dict | None): Aviso retirado da sessão.
        error (str | None): Mensagem de erro, se houver.

    Returns:
        dict: Contexto de emissions/emission_reg.html.
    """
    context = {
        "registration_type": "emissao-suspeita",  # marca a opção ativa no menu
        "needs_work_event": True,  # inclui o quadro do evento de trabalho
        "return_route": "registration_suspicious_emission",  # volta ao escolher o evento
        **work_event,  # work_event e work_events
        "form": data,
        "error": error,
        "opened_at": _opened_at(data),
        "notice": notice,
    }
    if work_event["work_event"]:
        context.update(emission_form_context(form, data, fiscal_id))
    return context


def _opened_at(data: EmissionFormData) -> datetime:
    """Manipulação: horário de abertura do formulário, no fuso de Brasília.

    Args:
        data (EmissionFormData): Valores do formulário.

    Returns:
        datetime: O horário enviado, ao reapresentar com erro; senão, agora.
    """
    if data.opened_at:
        try:
            return datetime.fromisoformat(data.opened_at).astimezone(TIMEZONE)
        except ValueError:
            pass
    return datetime.now(TIMEZONE)


# --- Consulta ---


@router.get(
    "/consulta/emissao-suspeita",
    response_class=HTMLResponse,
    name="query_suspicious_emission",
)
def show_emission_query(request: Request) -> HTMLResponse:
    """Lista as emissões do evento de trabalho, da mais recente à mais antiga.

    Sem evento de trabalho, a página pede que o usuário escolha um.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse: Lista de emissões ou escolha do evento.
    """
    notice = request.session.pop("notice", None)
    events = work_event_data(request)
    work_event = work_event_context(events, request.session.get("event_id"))
    context = _emission_query_context(work_event, notice)
    if context["work_event"]:
        event_id = context["work_event"]["ID_EVENTO"]
        try:
            with closing(EmissionHandler()) as handler:
                rows = handler.list_emissions(event_id)
                options = {
                    "identifications": handler.list_identifications(),
                    "statuses": handler.list_statuses(),
                    "municipalities": handler.list_municipalities(event_id),
                }
        except Error:
            logger.exception("Falha ao listar as emissões suspeitas.")
            context["form_unavailable"] = True
        else:
            context["emissions"] = emission_query_items(rows, options)
    return render_page(request, "emissions/emission_query.html", context)


@router.get(
    "/consulta/emissao-suspeita/{emission_id}",
    response_class=HTMLResponse,
    name="query_suspicious_emission_detail",
)
def show_emission(
    request: Request, emission_id: EmissionId, edit: bool = False
) -> HTMLResponse:
    """Mostra uma emissão do evento de trabalho, em leitura ou em edição.

    Só emissões do evento de trabalho são abertas; ele já garante que o
    usuário é da equipe ou usa um modo elevado, e por isso pode editar.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        emission_id (int): ID_EMISSAO_SUSPEITA.
        edit (bool): Abre o formulário em edição.

    Returns:
        HTMLResponse: Detalhe da emissão ou escolha do evento.

    Raises:
        HTTPException: Com status 404 se a emissão não for do evento de trabalho.
    """
    notice = request.session.pop("notice", None)
    events = work_event_data(request)
    work_event = work_event_context(events, request.session.get("event_id"))
    context = _emission_query_context(work_event, notice)
    if not context["work_event"]:
        return render_page(request, "emissions/emission_query.html", context)
    emission = _load_emission(emission_id, context["work_event"]["ID_EVENTO"])
    data = emission_form_values(emission)
    form = emission_form_data(
        emission["ID_EVENTO"],
        chosen_entity_id(data),
        chosen_municipality_code(data.municipality_ibge_code),
    )
    context.update(
        _emission_context(
            emission, data, form, request.session.get("fiscal_id"), read_only=not edit
        )
    )
    if not edit and form is not None:
        context["ute_comparison"] = ute_comparison(
            emission,
            form["options"]["utes"],
            emission["DH_EMISSAO"],
            emission["CO_MUNICIPIO_IBGE"],
        )
    return render_page(request, "emissions/emission_query_detail.html", context)


@router.post(
    "/consulta/emissao-suspeita/{emission_id}",
    response_model=None,
    name="save_query_suspicious_emission",
)
def save_emission_changes(
    request: Request,
    emission_id: EmissionId,
    data: Annotated[EmissionFormData, Form()],
    uploads: AttachmentUploads,
) -> HTMLResponse | RedirectResponse:
    """Valida e grava as alterações de uma emissão do evento de trabalho.

    Args:
        request (Request): Requisição com a sessão fiscal.
        emission_id (int): ID_EMISSAO_SUSPEITA.
        data (EmissionFormData): Campos enviados pelo formulário.
        uploads (list[AttachmentUpload]): Anexos novos.

    Returns:
        HTMLResponse | RedirectResponse: Formulário com o erro, ou a emissão
            em leitura com o aviso de sucesso.

    Raises:
        HTTPException: Com status 403 sem evento de trabalho, 404 se a
            emissão não for desse evento ou 503 se o formulário não carregar.
    """
    notice = request.session.pop("notice", None)
    events = work_event_data(request)
    work_event = work_event_context(events, request.session.get("event_id"))
    context = _emission_query_context(work_event, notice)
    if not context["work_event"]:
        raise HTTPException(403, "Escolha o evento de trabalho para editar a emissão.")
    event_id = context["work_event"]["ID_EVENTO"]
    emission = _load_emission(emission_id, event_id)
    # A mesma leitura do banco serve para validar e para reapresentar com erro.
    form = emission_form_data(
        event_id,
        chosen_entity_id(data),
        chosen_municipality_code(data.municipality_ibge_code),
    )
    if form is None:
        raise HTTPException(503, "Não foi possível carregar o formulário.")
    context.update(
        _emission_context(
            emission, data, form, request.session.get("fiscal_id"), read_only=False
        )
    )
    team = [fiscal["ID_FISCAL"] for fiscal in form["team"]]
    try:
        EmissionRegistration().update(
            emission_id, data, event_id, team, form["options"], uploads
        )
    except EmissionError as error:
        context["error"] = str(error)
        # O navegador não devolve os arquivos escolhidos: a tela pede de novo.
        context["lost_uploads"] = len(uploads)
        return render_page(
            request,
            "emissions/emission_query_detail.html",
            context,
            status_code=503 if error.unavailable else 400,
        )
    request.session["notice"] = {
        "kind": "sucesso",
        "title": "Emissão atualizada",
        "text": "As alterações da emissão foram gravadas.",
    }
    # O POST fica no mesmo endereço do detalhe.
    return RedirectResponse(str(emission_id), status_code=303)


@router.get(
    "/consulta/emissao-suspeita/{emission_id}/anexos/{attachment_id}",
    response_class=FileResponse,
    name="query_suspicious_emission_attachment",
)
def show_emission_attachment(
    request: Request, emission_id: EmissionId, attachment_id: EmissionId
) -> FileResponse:
    """Entrega o arquivo de um anexo de uma emissão do evento de trabalho.

    PDF e imagens abrem no navegador; os demais tipos são baixados. O nome é
    o do arquivo enviado.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        emission_id (int): ID_EMISSAO_SUSPEITA.
        attachment_id (int): ID_EMISSAO_SUSPEITA_ANEXO.

    Returns:
        FileResponse: Conteúdo do arquivo.

    Raises:
        HTTPException: Com status 403 sem evento de trabalho, 404 se o anexo
            não for uma emissão desse evento ou o arquivo faltar, e 503 se o
            banco falhar.
    """
    row = _load_emission_attachment(request, emission_id, attachment_id)
    return attachment_response(row, EmissionAttachments())


@router.get(
    "/consulta/emissao-suspeita/{emission_id}/anexos/{attachment_id}/miniatura",
    response_class=FileResponse,
    name="query_suspicious_emission_attachment_thumbnail",
)
def show_emission_attachment_thumbnail(
    request: Request, emission_id: EmissionId, attachment_id: EmissionId
) -> FileResponse:
    """Entrega a miniatura de uma imagem anexada a uma emissão do evento de trabalho.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        emission_id (int): ID_EMISSAO_SUSPEITA.
        attachment_id (int): ID_EMISSAO_SUSPEITA_ANEXO.

    Returns:
        FileResponse: Miniatura JPEG.

    Raises:
        HTTPException: Com status 403 sem evento de trabalho, 404 se o anexo
            não for uma emissão desse evento ou não tiver miniatura, e 503 se
            o banco falhar.
    """
    row = _load_emission_attachment(request, emission_id, attachment_id)
    return thumbnail_response(row, EmissionAttachments())


def _load_emission_attachment(
    request: Request, emission_id: int, attachment_id: int
) -> DbRow:
    """Lê um anexo e confere se ele é de uma emissão do evento de trabalho.

    Args:
        request (Request): Requisição com a sessão fiscal.
        emission_id (int): ID_EMISSAO_SUSPEITA do endereço.
        attachment_id (int): ID_EMISSAO_SUSPEITA_ANEXO.

    Returns:
        DbRow: Anexo lido pelo handler, com `ID_EVENTO`.

    Raises:
        HTTPException: Com status 403 sem evento de trabalho, 404 se o anexo
            não for uma emissão desse evento e 503 se o banco falhar.
    """
    events = work_event_data(request)
    work_event = work_event_context(events, request.session.get("event_id"))
    if not work_event["work_event"]:
        raise HTTPException(403, "Escolha o evento de trabalho para abrir o anexo.")
    try:
        with closing(EmissionHandler()) as handler:
            row = handler.get_attachment(emission_id, attachment_id)
    except Error as error:
        raise HTTPException(503, "Não foi possível consultar o anexo.") from error
    if row is None or row["ID_EVENTO"] != work_event["work_event"]["ID_EVENTO"]:
        raise HTTPException(404, "Anexo não encontrado no evento de trabalho.")
    return row


def _emission_query_context(work_event: dict, notice: dict | None) -> dict:
    """Manipulação: monta o contexto comum às páginas de consulta de emissão.

    Args:
        work_event (dict): Resultado de work_event_context.
        notice (dict | None): Aviso retirado da sessão.

    Returns:
        dict: Tipo da consulta, evento de trabalho, opções de escolha e aviso.
    """
    return {
        "query_type": "emissao-suspeita",  # marca a opção ativa no menu
        "return_route": "query_suspicious_emission",  # volta ao escolher o evento
        "notice": notice,
        **work_event,
    }


def _load_emission(emission_id: int, event_id: int) -> DbRow:
    """Lê uma emissão e confere se ela é do evento de trabalho.

    Args:
        emission_id (int): ID_EMISSAO_SUSPEITA.
        event_id (int): Evento de trabalho.

    Returns:
        DbRow: Emissão lida por EmissionHandler.get_emission.

    Raises:
        HTTPException: Com status 404 se a emissão não existir ou for de outro
            evento, ou 503 se o banco falhar.
    """
    try:
        with closing(EmissionHandler()) as handler:
            emission = handler.get_emission(emission_id)
    except Error as error:
        raise HTTPException(503, "Não foi possível consultar a emissão.") from error
    if emission is None or emission["ID_EVENTO"] != event_id:
        raise HTTPException(404, "Emissão não encontrada no evento de trabalho.")
    return emission


def _emission_context(
    emission: DbRow,
    data: EmissionFormData,
    form: dict | None,
    fiscal_id: int | None,
    *,
    read_only: bool,
) -> dict:
    """Manipulação: monta a parte do contexto que mostra uma emissão gravada.

    Completa o contexto de _emission_query_context; não lê o banco nem renderiza.

    Args:
        emission (DbRow): Emissão gravada, para o ID, o DH_CRIACAO e os anexos.
        data (EmissionFormData): Valores a exibir: os gravados ou os enviados.
        form (dict | None): Resultado de emission_form_data; None se o banco falhou.
        fiscal_id (int | None): Fiscal da sessão.
        read_only (bool): Mostra os campos desabilitados.

    Returns:
        dict: Chaves a juntar ao contexto de emissions/emission_query_detail.html.
    """
    return {
        "emission_id": emission["ID_EMISSAO_SUSPEITA"],
        "form": data,
        "read_only": read_only,
        "opened_at": emission["DH_CRIACAO"].astimezone(TIMEZONE),
        "attachments": attachment_items(
            emission.get("ANEXOS", []), "ID_EMISSAO_SUSPEITA_ANEXO"
        ),
        **emission_form_context(form, data, fiscal_id),
    }
