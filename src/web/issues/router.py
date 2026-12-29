"""Rotas do incidente: cadastro, consulta e anexos.

A busca de entidades e de responsáveis usa as rotas da etiquetagem
(lookup_entities, lookup_responsibles e search_responsibles), chamadas pelo
painel comum de common/entity_fields.html.
"""

import logging
from contextlib import closing
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Path, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from psycopg import Error

from src.infra.db_handler import DbRow
from src.modules.issues.issue_attachments import IssueAttachments
from src.modules.issues.issue_handler import IssueHandler
from src.modules.issues.issue_registration import IssueRegistration
from src.modules.issues.models import IssueError, IssueFormData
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
from src.web.issues.issue_form import (
    issue_form_context,
    issue_form_data,
    issue_form_values,
    issue_query_items,
)
from src.web.layout.rendering import render_page
from src.web.layout.work_event import (
    query_event_context,
    work_event_context,
    work_event_data,
)

logger = logging.getLogger(__name__)
# Depends(...) roda antes de toda rota deste roteador: confere a identidade
# enviada pelo NGINX e atualiza a sessão (fiscal_id, perfil, etc.).
router = APIRouter(dependencies=[Depends(UserSession().sync)])

IssueId = Annotated[int, Path(ge=1, le=2_147_483_647)]


# --- Cadastro ---


@router.get(
    "/cadastro/incidente", response_class=HTMLResponse, name="registration_issue"
)
def show_issue_form(request: Request) -> HTMLResponse:
    """Exibe o cadastro de incidente no evento de trabalho.

    Sem evento de trabalho, a página pede que o usuário escolha um.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse: Menu de cadastro com o formulário ou a escolha do evento.
    """
    notice = request.session.pop("notice", None)
    events = work_event_data(request)
    work_event = work_event_context(events, request.session.get("event_id"))
    form = None
    if work_event["work_event"]:
        form = issue_form_data(work_event["work_event"]["ID_EVENTO"])
    context = _issue_registration_context(
        IssueFormData(), request.session.get("fiscal_id"), work_event, form, notice
    )
    return render_page(request, "issues/issue_reg.html", context)


@router.post("/cadastro/incidente", response_model=None, name="save_issue")
def save_issue(
    request: Request,
    data: Annotated[IssueFormData, Form()],
    uploads: AttachmentUploads,
) -> HTMLResponse | RedirectResponse:
    """Valida e grava o incidente no evento de trabalho.

    Só quem pode registrar no evento (equipe, coordenador ou modo admin)
    chega até aqui com um evento de trabalho; os demais voltam à escolha do
    evento. A mesma leitura do banco serve para validar e, se houver erro,
    para reapresentar o formulário.

    Args:
        request (Request): Requisição com a sessão fiscal.
        data (IssueFormData): Campos enviados pelo formulário.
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
        context = _issue_registration_context(
            data,
            fiscal_id,
            work_event,
            None,
            notice,
            error="Escolha o evento de trabalho para registrar.",
        )
        return render_page(request, "issues/issue_reg.html", context, status_code=403)
    event_id = work_event["work_event"]["ID_EVENTO"]
    form = issue_form_data(
        event_id,
        chosen_entity_id(data),
        chosen_municipality_code(data.municipality_ibge_code),
    )
    if form is None:
        context = _issue_registration_context(data, fiscal_id, work_event, form, notice)
        return render_page(request, "issues/issue_reg.html", context, status_code=503)
    team = [fiscal["ID_FISCAL"] for fiscal in form["team"]]
    try:
        IssueRegistration().register(
            data, event_id, team, form["options"], uploads, author_id=fiscal_id
        )
    except IssueError as error:
        context = _issue_registration_context(
            data, fiscal_id, work_event, form, notice, error=str(error)
        )
        # O navegador não devolve os arquivos escolhidos: a tela pede de novo.
        context["lost_uploads"] = len(uploads)
        return render_page(
            request,
            "issues/issue_reg.html",
            context,
            status_code=503 if error.unavailable else 400,
        )

    request.session["notice"] = {
        "kind": "sucesso",
        "title": "Incidente cadastrado",
        "text": "O incidente foi gravado e abriu um ticket. Preencha o próximo.",
    }
    # Como na emissão, o próximo incidente não herda a entidade.
    # Relativo ao endereço do POST: funciona também atrás do proxy.
    return RedirectResponse("incidente", status_code=303)


def _issue_registration_context(
    data: IssueFormData,
    fiscal_id: int | None,
    work_event: dict,
    form: dict | None,
    notice: dict | None,
    *,
    error: str | None = None,
) -> dict:
    """Manipulação: monta o contexto da página de cadastro do incidente.

    Não lê o banco, não altera a sessão e não renderiza: recebe o que a rota
    já coletou.

    Args:
        data (IssueFormData): Valores a reapresentar (vazios num formulário novo).
        fiscal_id (int | None): Fiscal da sessão.
        work_event (dict): Resultado de work_event_context.
        form (dict | None): Resultado de issue_form_data; None se o banco
            falhou ou se não há evento de trabalho.
        notice (dict | None): Aviso retirado da sessão.
        error (str | None): Mensagem de erro, se houver.

    Returns:
        dict: Contexto de issues/issue_reg.html.
    """
    context = {
        "registration_type": "incidente",  # marca a opção ativa no menu
        "needs_work_event": True,  # inclui o quadro do evento de trabalho
        "return_route": "registration_issue",  # volta ao escolher o evento
        **work_event,  # work_event e work_events
        "form": data,
        "error": error,
        "opened_at": _opened_at(data),
        "notice": notice,
    }
    if work_event["work_event"]:
        context.update(issue_form_context(form, data, fiscal_id))
    return context


def _opened_at(data: IssueFormData) -> datetime:
    """Manipulação: horário de abertura do formulário, no fuso de Brasília.

    Args:
        data (IssueFormData): Valores do formulário.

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


@router.get("/consulta/incidente", response_class=HTMLResponse, name="query_issue")
def show_issue_query(request: Request) -> HTMLResponse:
    """Lista os incidentes do evento de trabalho, do mais recente ao mais antigo.

    Sem evento de trabalho, a página pede que o usuário escolha um.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse: Lista de incidentes ou escolha do evento.
    """
    context = _issue_query_context(request)
    if context["work_event"]:
        event_id = context["work_event"]["ID_EVENTO"]
        try:
            with closing(IssueHandler()) as handler:
                rows = handler.list_issues(event_id)
                options = {
                    "types": handler.list_types(),
                    "statuses": handler.list_statuses(),
                    "municipalities": handler.list_municipalities(event_id),
                }
        except Error:
            logger.exception("Falha ao listar os incidentes.")
            context["form_unavailable"] = True
        else:
            context["issues"] = issue_query_items(rows, options)
    return render_page(request, "issues/issue_query.html", context)


@router.get(
    "/consulta/incidente/{issue_id}",
    response_class=HTMLResponse,
    name="query_issue_detail",
)
def show_issue(request: Request, issue_id: IssueId, edit: bool = False) -> HTMLResponse:
    """Mostra um incidente do evento de trabalho, em leitura ou em edição.

    Só incidentes do evento escolhido são abertos. Qualquer usuário os consulta;
    a edição exige poder registrar no evento.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        issue_id (int): ID_INCIDENTE.
        edit (bool): Abre em edição. É ignorado para quem só consulta.

    Returns:
        HTMLResponse: Detalhe do incidente ou escolha do evento.

    Raises:
        HTTPException: Com status 404 se o incidente não for do evento de
            trabalho, ou 503 se o banco falhar.
    """
    context = _issue_query_context(request)
    if not context["work_event"]:
        return render_page(request, "issues/issue_query.html", context)
    event_id = context["work_event"]["ID_EVENTO"]
    issue = _load_issue(issue_id, event_id)
    data = issue_form_values(issue)
    edit = edit and context["can_register"]
    form = issue_form_data(
        event_id,
        chosen_entity_id(data),
        chosen_municipality_code(data.municipality_ibge_code),
    )
    context.update(
        _issue_context(
            issue, data, form, request.session.get("fiscal_id"), read_only=not edit
        )
    )
    return render_page(request, "issues/issue_query_detail.html", context)


@router.post(
    "/consulta/incidente/{issue_id}", response_model=None, name="save_query_issue"
)
def save_issue_changes(
    request: Request,
    issue_id: IssueId,
    data: Annotated[IssueFormData, Form()],
    uploads: AttachmentUploads,
) -> HTMLResponse | RedirectResponse:
    """Valida e grava as alterações de um incidente do evento de trabalho.

    Args:
        request (Request): Requisição com a sessão fiscal.
        issue_id (int): ID_INCIDENTE.
        data (IssueFormData): Campos enviados pelo formulário.
        uploads (list[AttachmentUpload]): Anexos novos.

    Returns:
        HTMLResponse | RedirectResponse: Formulário com o erro, ou o incidente
            em leitura com o aviso de sucesso.

    Raises:
        HTTPException: Com status 403 sem evento de trabalho, 404 se o
            incidente não for desse evento ou 503 se o formulário não carregar.
    """
    context = _issue_query_context(request)
    if not context["can_register"]:
        raise HTTPException(403, "Só a equipe do evento edita o incidente.")
    event_id = context["work_event"]["ID_EVENTO"]
    issue = _load_issue(issue_id, event_id)
    # A mesma leitura do banco serve para validar e para reapresentar com erro.
    form = issue_form_data(
        event_id,
        chosen_entity_id(data),
        chosen_municipality_code(data.municipality_ibge_code),
    )
    if form is None:
        raise HTTPException(503, "Não foi possível carregar o formulário.")
    team = [fiscal["ID_FISCAL"] for fiscal in form["team"]]
    try:
        IssueRegistration().update(
            issue_id, data, event_id, team, form["options"], uploads
        )
    except IssueError as error:
        context.update(
            _issue_context(
                issue, data, form, request.session.get("fiscal_id"), read_only=False
            )
        )
        context["error"] = str(error)
        # O navegador não devolve os arquivos escolhidos: a tela pede de novo.
        context["lost_uploads"] = len(uploads)
        return render_page(
            request,
            "issues/issue_query_detail.html",
            context,
            status_code=503 if error.unavailable else 400,
        )
    request.session["notice"] = {
        "kind": "sucesso",
        "title": "Incidente atualizado",
        "text": "As alterações do incidente foram gravadas.",
    }
    # O POST fica no mesmo endereço do detalhe.
    return RedirectResponse(str(issue_id), status_code=303)


@router.get(
    "/consulta/incidente/{issue_id}/anexos/{attachment_id}",
    response_class=FileResponse,
    name="query_issue_attachment",
)
def show_issue_attachment(
    request: Request, issue_id: IssueId, attachment_id: IssueId
) -> FileResponse:
    """Entrega o arquivo de um anexo de um incidente do evento de trabalho.

    PDF e imagens abrem no navegador; os demais tipos são baixados. O nome é
    o do arquivo enviado.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        issue_id (int): ID_INCIDENTE.
        attachment_id (int): ID_INCIDENTE_ANEXO.

    Returns:
        FileResponse: Conteúdo do arquivo.

    Raises:
        HTTPException: Com status 403 sem evento de trabalho, 404 se o anexo
            não for de um incidente desse evento ou o arquivo faltar, e 503 se
            o banco falhar.
    """
    row = _load_issue_attachment(request, issue_id, attachment_id)
    return attachment_response(row, IssueAttachments())


@router.get(
    "/consulta/incidente/{issue_id}/anexos/{attachment_id}/miniatura",
    response_class=FileResponse,
    name="query_issue_attachment_thumbnail",
)
def show_issue_attachment_thumbnail(
    request: Request, issue_id: IssueId, attachment_id: IssueId
) -> FileResponse:
    """Entrega a miniatura de uma imagem anexada a um incidente do evento de trabalho.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        issue_id (int): ID_INCIDENTE.
        attachment_id (int): ID_INCIDENTE_ANEXO.

    Returns:
        FileResponse: Miniatura JPEG.

    Raises:
        HTTPException: Com status 403 sem evento de trabalho, 404 se o anexo
            não for de um incidente desse evento ou não tiver miniatura, e 503
            se o banco falhar.
    """
    row = _load_issue_attachment(request, issue_id, attachment_id)
    return thumbnail_response(row, IssueAttachments())


def _load_issue_attachment(
    request: Request, issue_id: int, attachment_id: int
) -> DbRow:
    """Lê um anexo e confere se ele é de um incidente do evento de trabalho.

    Args:
        request (Request): Requisição com a sessão fiscal.
        issue_id (int): ID_INCIDENTE do endereço.
        attachment_id (int): ID_INCIDENTE_ANEXO.

    Returns:
        DbRow: Anexo lido pelo handler, com `ID_EVENTO`.

    Raises:
        HTTPException: Com status 403 sem evento de trabalho, 404 se o anexo
            não for de um incidente desse evento e 503 se o banco falhar.
    """
    work_event = query_event_context(request)
    if not work_event["work_event"]:
        raise HTTPException(403, "Escolha o evento de trabalho para abrir o anexo.")
    try:
        with closing(IssueHandler()) as handler:
            row = handler.get_attachment(issue_id, attachment_id)
    except Error as error:
        raise HTTPException(503, "Não foi possível consultar o anexo.") from error
    if row is None or row["ID_EVENTO"] != work_event["work_event"]["ID_EVENTO"]:
        raise HTTPException(404, "Anexo não encontrado no evento de trabalho.")
    return row


def _issue_query_context(request: Request) -> dict:
    """Monta o contexto comum às páginas de consulta de incidente.

    Retira da sessão o aviso a exibir.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        dict: Tipo da consulta, evento de trabalho, opções de escolha e aviso.
    """
    return {
        "query_type": "incidente",  # marca a opção ativa no menu
        "return_route": "query_issue",  # volta ao escolher o evento
        "notice": request.session.pop("notice", None),
        **query_event_context(request),
    }


def _load_issue(issue_id: int, event_id: int) -> DbRow:
    """Lê um incidente e confere se ele é do evento de trabalho.

    Args:
        issue_id (int): ID_INCIDENTE.
        event_id (int): Evento de trabalho.

    Returns:
        DbRow: Incidente lido por IssueHandler.get_issue.

    Raises:
        HTTPException: Com status 404 se o incidente não existir ou for de
            outro evento, ou 503 se o banco falhar.
    """
    try:
        with closing(IssueHandler()) as handler:
            issue = handler.get_issue(issue_id)
    except Error as error:
        raise HTTPException(503, "Não foi possível consultar o incidente.") from error
    if issue is None or issue["ID_EVENTO"] != event_id:
        raise HTTPException(404, "Incidente não encontrado no evento de trabalho.")
    return issue


def _issue_context(
    issue: DbRow,
    data: IssueFormData,
    form: dict | None,
    fiscal_id: int | None,
    *,
    read_only: bool,
) -> dict:
    """Manipulação: monta a parte do contexto que mostra um incidente gravado.

    Completa o contexto de _issue_query_context; não lê o banco nem renderiza.

    Args:
        issue (DbRow): Incidente gravado, para o ID, o DH_CRIACAO e os anexos.
        data (IssueFormData): Valores a exibir: os gravados ou os enviados.
        form (dict | None): Resultado de issue_form_data; None se o banco falhou.
        fiscal_id (int | None): Fiscal da sessão.
        read_only (bool): Mostra os campos desabilitados.

    Returns:
        dict: Chaves a juntar ao contexto de issues/issue_query_detail.html.
    """
    return {
        "issue_id": issue["ID_INCIDENTE"],
        "form": data,
        "read_only": read_only,
        "opened_at": issue["DH_CRIACAO"].astimezone(TIMEZONE),
        "attachments": attachment_items(issue["ANEXOS"], "ID_INCIDENTE_ANEXO"),
        **issue_form_context(form, data, fiscal_id),
    }
