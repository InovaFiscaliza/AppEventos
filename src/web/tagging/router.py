"""Rotas do teste e etiquetagem: cadastro, consulta, buscas e anexos."""

import logging
from contextlib import closing
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Path, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from psycopg import Error

from src.infra.db_handler import DbRow
from src.modules.session.user_session import UserSession
from src.modules.tagging.models import (
    MAX_BATCH_CODE_LENGTH,
    UTE_LICENSE,
    TaggingError,
    TaggingFormData,
)
from src.modules.tagging.tagging_attachments import TaggingAttachments
from src.modules.tagging.tagging_handler import TaggingHandler
from src.modules.tagging.tagging_registration import TaggingRegistration
from src.web.common.attachment_responses import (
    attachment_response,
    thumbnail_response,
)
from src.web.common.attachment_uploads import AttachmentUploads
from src.web.common.record_form import (
    TIMEZONE,
    attachment_items,
    chosen_entity_id,
    entity_json,
    responsible_json,
)
from src.web.layout.rendering import render_page
from src.web.layout.work_event import (
    query_event_context,
    work_event_context,
    work_event_data,
)
from src.web.tagging.label_query import label_query_context
from src.web.tagging.tagging_form import (
    tagging_form_context,
    tagging_form_data,
    tagging_form_values,
)
from src.web.utes.ute_views import ute_comparison

logger = logging.getLogger(__name__)
# Depends(...) roda antes de toda rota deste roteador: confere a identidade
# enviada pelo NGINX e atualiza a sessão (fiscal_id, perfil, etc.).
router = APIRouter(dependencies=[Depends(UserSession().sync)])


# --- Cadastro ---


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
    return render_page(request, "tagging/tagging_reg.html", context)


@router.post("/cadastro/teste-e-etiquetagem", response_model=None, name="save_tagging")
def save_tagging(
    request: Request,
    data: Annotated[TaggingFormData, Form()],
    uploads: AttachmentUploads,
) -> HTMLResponse | RedirectResponse:
    """Valida e grava o teste no evento de trabalho.

    Só quem pode registrar no evento (equipe, coordenador ou modo admin)
    chega até aqui com um evento de trabalho; os demais voltam à escolha do evento.
    A mesma leitura do banco serve para validar e, se houver erro, para
    reapresentar o formulário.

    Args:
        request (Request): Requisição com a sessão fiscal.
        data (TaggingFormData): Campos enviados pelo formulário.
        uploads (list[AttachmentUpload]): Documentos e evidências escolhidos.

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
            request, "tagging/tagging_reg.html", context, status_code=403
        )
    event_id = work_event["work_event"]["ID_EVENTO"]
    form = tagging_form_data(event_id, chosen_entity_id(data))
    if form is None:
        context = _tagging_registration_context(
            data, fiscal_id, work_event, form, notice
        )
        return render_page(
            request, "tagging/tagging_reg.html", context, status_code=503
        )
    team = [fiscal["ID_FISCAL"] for fiscal in form["team"]]
    try:
        _, entity_id = TaggingRegistration().register(
            data, event_id, team, form["options"], uploads
        )
    except TaggingError as error:
        context = _tagging_registration_context(
            data, fiscal_id, work_event, form, notice, error=str(error)
        )
        # O navegador não devolve os arquivos escolhidos: a tela pede de novo.
        context["lost_uploads"] = len(uploads)
        return render_page(
            request,
            "tagging/tagging_reg.html",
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
def lookup_entities(
    request: Request,
    q: str = Query("", max_length=200),
    event_id: int | None = Query(None, ge=1, le=2_147_483_647),
) -> list[dict]:
    """Procura entidades já cadastradas pelo nome ou CPF/CNPJ.

    Com o evento, as já registradas nele vêm primeiro; sem texto, só elas, que
    o formulário oferece antes de o fiscal digitar.

    Args:
        request (Request): Requisição com o fiscal da sessão.
        q (str): Texto digitado; menos de 2 caracteres não busca.
        event_id (int | None): Evento de trabalho.

    Returns:
        list[dict]: Entidades com `id`, `profile`, `name` e `document`: até 10
            na busca ou todas as do evento. Com o evento, trazem também
            `in_event`, `responsibles` (quantidade nele) e `last_event`, o nome
            do último evento das que não estão nele, ou vazio.

    Raises:
        HTTPException: Com status 401 sem identidade ou 503 se o banco falhar.
    """
    if request.session.get("fiscal_id") is None:
        raise HTTPException(401, "Sua identidade não foi reconhecida.")
    term = q.strip()
    lists_event = event_id is not None and not term
    if len(term) < 2 and not lists_event:
        return []
    try:
        with closing(TaggingHandler()) as handler:
            if lists_event:
                rows = handler.list_event_entities(event_id)
            elif event_id is not None:
                rows = handler.find_event_entities(term, event_id)
            else:
                rows = handler.find_entities(term)
    except Error as error:
        raise HTTPException(503, "Não foi possível consultar as entidades.") from error
    if event_id is None:
        return [entity_json(row) for row in rows]
    return [
        {
            **entity_json(row),
            "in_event": lists_event or row["IN_EVENTO"],
            "responsibles": row["QT_RESPONSAVEIS"],
            "last_event": row.get("NO_ULTIMO_EVENTO") or "",
        }
        for row in rows
    ]


@router.get("/cadastro/teste-e-etiquetagem/responsaveis", name="lookup_responsibles")
def lookup_responsibles(
    request: Request,
    event_id: int = Query(ge=1, le=2_147_483_647),
    entity_id: int = Query(ge=1, le=2_147_483_647),
    previous: bool = False,
) -> list[dict]:
    """Lista quem já representa a entidade no evento ou a representou em outros.

    Usado quando o fiscal escolhe uma entidade na busca: os responsáveis já
    vinculados valem para o teste e não precisam ser informados de novo. Os de
    outros eventos são só sugestões: o responsável pode ter mudado.

    Args:
        request (Request): Requisição com o fiscal da sessão.
        event_id (int): Evento do teste.
        entity_id (int): Entidade escolhida.
        previous (bool): Lista os de outros eventos, no lugar dos do evento.

    Returns:
        list[dict]: Responsáveis com `id`, `name`, `document`, `foreign`,
            `phone` e `email`; os de outros eventos trazem também `event`, o
            nome do último.

    Raises:
        HTTPException: Com status 401 sem identidade ou 503 se o banco falhar.
    """
    if request.session.get("fiscal_id") is None:
        raise HTTPException(401, "Sua identidade não foi reconhecida.")
    try:
        with closing(TaggingHandler()) as handler:
            if previous:
                rows = handler.list_previous_responsibles(event_id, entity_id)
            else:
                rows = handler.list_responsibles(event_id, entity_id)
    except Error as error:
        raise HTTPException(
            503, "Não foi possível consultar os responsáveis."
        ) from error
    if previous:
        return [{**responsible_json(row), "event": row["NO_EVENTO"]} for row in rows]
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
        dict: Contexto de tagging/tagging_reg.html.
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


# --- Consulta ---

TestId = Annotated[int, Path(ge=1, le=2_147_483_647)]


@router.get(
    "/consulta/teste-e-etiquetagem", response_class=HTMLResponse, name="query_tagging"
)
def show_tagging_query(request: Request) -> HTMLResponse:
    """Lista os testes do evento de trabalho, do mais recente ao mais antigo.

    Sem evento de trabalho, a página pede que o usuário escolha um.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse: Lista de testes ou escolha do evento.
    """
    notice = request.session.pop("notice", None)
    work_event = query_event_context(request)
    context = _tagging_query_context(work_event, notice)
    if context["work_event"]:
        try:
            with closing(TaggingHandler()) as handler:
                tests = handler.list_tests(context["work_event"]["ID_EVENTO"])
                kinds = {
                    row["CO_TIPO_EQUIPAMENTO"]: row["DE_TIPO_EQUIPAMENTO"]
                    for row in handler.list_equipment_types()
                }
        except Error:
            logger.exception("Falha ao listar os testes de etiquetagem.")
            context["form_unavailable"] = True
        else:
            context["tests"] = [
                {
                    **test,
                    "equipment_type": kinds.get(
                        test["CO_TIPO_EQUIPAMENTO"], test["CO_TIPO_EQUIPAMENTO"]
                    ),
                    "created_at": test["DH_CRIACAO"].astimezone(TIMEZONE),
                    "is_ute_pending": test["CO_LICENCA"] == UTE_LICENSE
                    and test["ID_UTE"] is None,
                }
                for test in tests
            ]
    return render_page(request, "tagging/tagging_query.html", context)


@router.get("/consulta/etiqueta", response_class=HTMLResponse, name="query_label")
def show_label_query(
    request: Request,
    number: Annotated[str, Query(max_length=60)] = "",
    acronym: Annotated[str, Query(max_length=MAX_BATCH_CODE_LENGTH)] = "",
) -> HTMLResponse:
    """Diz de qual equipamento é a etiqueta vista em campo.

    Procura nos lotes do evento escolhido e do grupo dele. Aberta a qualquer
    usuário, como as outras consultas.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        number (str): Número da etiqueta, com ou sem o prefixo.
        acronym (str): Prefixo escolhido na lista.

    Returns:
        HTMLResponse: Busca e resultado, ou a escolha do evento.
    """
    context = {
        "query_type": "etiqueta",
        "return_route": "query_label",
        "number": number.strip(),
        "acronym": acronym,
        **query_event_context(request),
    }
    if context["work_event"]:
        event_id = context["work_event"]["ID_EVENTO"]
        context.update(
            label_query_context(event_id, context["work_events"], number, acronym)
        )
    return render_page(request, "tagging/label_query.html", context)


@router.get(
    "/consulta/teste-e-etiquetagem/{test_id}",
    response_class=HTMLResponse,
    name="query_tagging_detail",
)
def show_tagging_test(
    request: Request, test_id: TestId, edit: bool = False
) -> HTMLResponse:
    """Mostra um teste do evento de trabalho, em leitura ou em edição.

    Só testes do evento escolhido são abertos. Qualquer usuário os consulta; a
    edição exige poder registrar no evento.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        test_id (int): ID_TESTE_ETIQUETAGEM.
        edit (bool): Abre em edição. É ignorado para quem só consulta.

    Returns:
        HTMLResponse: Detalhe do teste ou escolha do evento.

    Raises:
        HTTPException: Com status 404 se o teste não for do evento de trabalho.
    """
    notice = request.session.pop("notice", None)
    work_event = query_event_context(request)
    context = _tagging_query_context(work_event, notice)
    if not context["work_event"]:
        return render_page(request, "tagging/tagging_query.html", context)
    test = _load_tagging_test(test_id, context["work_event"]["ID_EVENTO"])
    data = tagging_form_values(test)
    form = tagging_form_data(test["ID_EVENTO"], chosen_entity_id(data), test_id)
    edit = edit and context["can_register"]
    context.update(
        _tagging_test_context(
            test, data, form, request.session.get("fiscal_id"), read_only=not edit
        )
    )
    if not edit and form is not None and test["CO_LICENCA"] == UTE_LICENSE:
        # O teste não tem local próprio: vale o município do evento.
        context["ute_comparison"] = ute_comparison(
            test,
            form["options"]["utes"],
            test["DH_CRIACAO"],
            form["event"]["CO_MUNICIPIO_IBGE"],
        )
    return render_page(request, "tagging/tagging_query_detail.html", context)


@router.post(
    "/consulta/teste-e-etiquetagem/{test_id}",
    response_model=None,
    name="save_query_tagging",
)
def save_tagging_test(
    request: Request,
    test_id: TestId,
    data: Annotated[TaggingFormData, Form()],
    uploads: AttachmentUploads,
) -> HTMLResponse | RedirectResponse:
    """Valida e grava as alterações de um teste do evento de trabalho.

    Args:
        request (Request): Requisição com a sessão fiscal.
        test_id (int): ID_TESTE_ETIQUETAGEM.
        data (TaggingFormData): Campos enviados pelo formulário.
        uploads (list[AttachmentUpload]): Documentos e evidências novos.

    Returns:
        HTMLResponse | RedirectResponse: Formulário com o erro, ou o teste
            em leitura com o aviso de sucesso.

    Raises:
        HTTPException: Com status 403 sem evento de trabalho ou 404 se o
            teste não for desse evento.
    """
    notice = request.session.pop("notice", None)
    events = work_event_data(request)
    work_event = work_event_context(events, request.session.get("event_id"))
    context = _tagging_query_context(work_event, notice)
    if not context["work_event"]:
        raise HTTPException(403, "Escolha o evento de trabalho para editar o teste.")
    event_id = context["work_event"]["ID_EVENTO"]
    test = _load_tagging_test(test_id, event_id)
    # A mesma leitura do banco serve para validar e para reapresentar com erro.
    form = tagging_form_data(event_id, chosen_entity_id(data), test_id)
    if form is None:
        raise HTTPException(503, "Não foi possível carregar o formulário.")
    context.update(
        _tagging_test_context(
            test, data, form, request.session.get("fiscal_id"), read_only=False
        )
    )
    team = [fiscal["ID_FISCAL"] for fiscal in form["team"]]
    try:
        TaggingRegistration().update(
            test_id, data, event_id, team, form["options"], uploads
        )
    except TaggingError as error:
        context["error"] = str(error)
        # O navegador não devolve os arquivos escolhidos: a tela pede de novo.
        context["lost_uploads"] = len(uploads)
        return render_page(
            request,
            "tagging/tagging_query_detail.html",
            context,
            status_code=503 if error.unavailable else 400,
        )
    request.session["notice"] = {
        "kind": "sucesso",
        "title": "Teste atualizado",
        "text": "As alterações do teste foram gravadas.",
    }
    # O POST fica no mesmo endereço do detalhe.
    return RedirectResponse(str(test_id), status_code=303)


@router.get(
    "/consulta/teste-e-etiquetagem/{test_id}/anexos/{attachment_id}",
    response_class=FileResponse,
    name="query_tagging_attachment",
)
def show_tagging_attachment(
    request: Request, test_id: TestId, attachment_id: TestId
) -> FileResponse:
    """Entrega o arquivo de um anexo de um teste do evento de trabalho.

    PDF e imagens abrem no navegador; os demais tipos são baixados. O nome é
    o do arquivo enviado.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        test_id (int): ID_TESTE_ETIQUETAGEM.
        attachment_id (int): ID_TESTE_ETIQUETAGEM_ANEXO.

    Returns:
        FileResponse: Conteúdo do arquivo.

    Raises:
        HTTPException: Com status 403 sem evento de trabalho, 404 se o anexo
            não for um teste desse evento ou o arquivo faltar, e 503 se o
            banco falhar.
    """
    row = _load_tagging_attachment(request, test_id, attachment_id)
    return attachment_response(row, TaggingAttachments())


@router.get(
    "/consulta/teste-e-etiquetagem/{test_id}/anexos/{attachment_id}/miniatura",
    response_class=FileResponse,
    name="query_tagging_attachment_thumbnail",
)
def show_tagging_attachment_thumbnail(
    request: Request, test_id: TestId, attachment_id: TestId
) -> FileResponse:
    """Entrega a miniatura de uma imagem anexada a um teste do evento de trabalho.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        test_id (int): ID_TESTE_ETIQUETAGEM.
        attachment_id (int): ID_TESTE_ETIQUETAGEM_ANEXO.

    Returns:
        FileResponse: Miniatura JPEG.

    Raises:
        HTTPException: Com status 403 sem evento de trabalho, 404 se o anexo
            não for um teste desse evento ou não tiver miniatura, e 503 se
            o banco falhar.
    """
    row = _load_tagging_attachment(request, test_id, attachment_id)
    return thumbnail_response(row, TaggingAttachments())


def _load_tagging_attachment(
    request: Request, test_id: int, attachment_id: int
) -> DbRow:
    """Lê um anexo e confere se ele é de um teste do evento de trabalho.

    Args:
        request (Request): Requisição com a sessão fiscal.
        test_id (int): ID_TESTE_ETIQUETAGEM do endereço.
        attachment_id (int): ID_TESTE_ETIQUETAGEM_ANEXO.

    Returns:
        DbRow: Anexo lido pelo handler, com `ID_EVENTO`.

    Raises:
        HTTPException: Com status 403 sem evento de trabalho, 404 se o anexo
            não for um teste desse evento e 503 se o banco falhar.
    """
    work_event = query_event_context(request)
    if not work_event["work_event"]:
        raise HTTPException(403, "Escolha o evento de trabalho para abrir o anexo.")
    try:
        with closing(TaggingHandler()) as handler:
            row = handler.get_attachment(test_id, attachment_id)
    except Error as error:
        raise HTTPException(503, "Não foi possível consultar o anexo.") from error
    if row is None or row["ID_EVENTO"] != work_event["work_event"]["ID_EVENTO"]:
        raise HTTPException(404, "Anexo não encontrado no evento de trabalho.")
    return row


def _tagging_query_context(work_event: dict, notice: dict | None) -> dict:
    """Manipulação: monta o contexto comum às páginas de consulta de teste.

    Args:
        work_event (dict): Resultado de work_event_context.
        notice (dict | None): Aviso retirado da sessão.

    Returns:
        dict: Tipo da consulta, evento de trabalho, opções de escolha e aviso.
    """
    return {
        "query_type": "teste-e-etiquetagem",  # marca a opção ativa no menu
        "return_route": "query_tagging",  # para onde voltar ao escolher o evento
        "notice": notice,
        **work_event,
    }


def _load_tagging_test(test_id: int, event_id: int) -> DbRow:
    """Lê um teste e confere se ele é do evento de trabalho.

    Args:
        test_id (int): ID_TESTE_ETIQUETAGEM.
        event_id (int): Evento de trabalho.

    Returns:
        DbRow: Teste lido por TaggingHandler.get_test.

    Raises:
        HTTPException: Com status 404 se o teste não existir ou for de outro
            evento, ou 503 se o banco falhar.
    """
    try:
        with closing(TaggingHandler()) as handler:
            test = handler.get_test(test_id)
    except Error as error:
        raise HTTPException(503, "Não foi possível consultar o teste.") from error
    if test is None or test["ID_EVENTO"] != event_id:
        raise HTTPException(404, "Teste não encontrado no evento de trabalho.")
    return test


def _tagging_test_context(
    test: DbRow,
    data: TaggingFormData,
    form: dict | None,
    fiscal_id: int | None,
    *,
    read_only: bool,
) -> dict:
    """Manipulação: monta a parte do contexto que mostra um teste gravado.

    Completa o contexto de _tagging_query_context; não lê o banco nem renderiza.

    Args:
        test (DbRow): Teste gravado, para o ID e o DH_CRIACAO.
        data (TaggingFormData): Valores a exibir: os gravados ou os enviados.
        form (dict | None): Resultado de tagging_form_data; None se o banco falhou.
        fiscal_id (int | None): Fiscal da sessão.
        read_only (bool): Mostra os campos desabilitados.

    Returns:
        dict: Chaves a juntar ao contexto de tagging/tagging_query_detail.html.
    """
    return {
        "test_id": test["ID_TESTE_ETIQUETAGEM"],
        "form": data,
        "read_only": read_only,
        "opened_at": test["DH_CRIACAO"].astimezone(TIMEZONE),
        "attachments": attachment_items(
            test.get("ANEXOS", []), "ID_TESTE_ETIQUETAGEM_ANEXO"
        ),
        **tagging_form_context(form, data, fiscal_id),
    }
