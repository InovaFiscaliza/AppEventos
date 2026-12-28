"""Rotas do incidente: cadastro e consulta.

A busca de entidades e de responsáveis usa as rotas da etiquetagem
(lookup_entities, lookup_responsibles e search_responsibles), chamadas pelo
painel comum de common/entity_fields.html.
"""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from src.modules.issues.issue_registration import IssueRegistration
from src.modules.issues.models import IssueError, IssueFormData
from src.modules.session.user_session import UserSession
from src.web.common.attachment_uploads import AttachmentUploads
from src.web.common.record_form import (
    TIMEZONE,
    chosen_entity_id,
    chosen_municipality_code,
)
from src.web.issues.issue_form import issue_form_context, issue_form_data
from src.web.layout.rendering import render_page
from src.web.layout.work_event import work_event_context, work_event_data

# Depends(...) roda antes de toda rota deste roteador: confere a identidade
# enviada pelo NGINX e atualiza a sessão (fiscal_id, perfil, etc.).
router = APIRouter(dependencies=[Depends(UserSession().sync)])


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
    """Exibe a consulta de incidentes.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse: Menu de consulta com incidentes selecionado.
    """
    return render_page(request, "issues/issue_query.html", {"query_type": "incidente"})
