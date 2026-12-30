"""Rotas do teste e etiquetagem: cadastro, consulta, etiquetas e anexos."""

from contextlib import closing
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from psycopg import Error

from src.modules.common.models import MAX_INTEGER
from src.modules.session.user_session import UserSession
from src.modules.tagging.models import MAX_BATCH_CODE_LENGTH, TaggingFormData
from src.modules.tagging.tagging_handler import TaggingHandler
from src.modules.tagging.tagging_registration import TaggingRegistration
from src.web.common.access import require_fiscal
from src.web.common.attachment_uploads import AttachmentUploads
from src.web.common.parameters import (
    OptionalQueryId,
    PathId,
    QueryId,
)
from src.web.layout.rendering import render_page
from src.web.layout.work_event import query_event_context
from src.web.tagging.label_query import label_query_context
from src.web.tagging.tagging_pages import TaggingPages

router = APIRouter(dependencies=[Depends(UserSession().sync)])
pages = TaggingPages()


@router.get(
    "/cadastro/teste-e-etiquetagem",
    response_class=HTMLResponse,
    name="registration_tagging",
)
def show_tagging_form(
    request: Request, entity_id: OptionalQueryId = None
) -> HTMLResponse:
    """Mostra o formulário do teste no evento de trabalho.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        entity_id (int | None): Entidade já preenchida, se houver.

    Returns:
        HTMLResponse: Menu de cadastro com o formulário ou a escolha do evento.
    """
    return pages.show_form(request, entity_id)


@router.post("/cadastro/teste-e-etiquetagem", response_model=None, name="save_tagging")
def save_tagging(
    request: Request,
    data: Annotated[TaggingFormData, Form()],
    uploads: AttachmentUploads,
) -> HTMLResponse | RedirectResponse:
    """Valida e grava o teste no evento de trabalho.

    Args:
        request (Request): Requisição com a sessão fiscal.
        data (TaggingFormData): Campos enviados pelo formulário.
        uploads (list[AttachmentUpload]): Arquivos escolhidos.

    Returns:
        HTMLResponse | RedirectResponse: Formulário com o erro ou um novo.
    """
    return pages.save(request, data, uploads)


@router.get(
    "/consulta/teste-e-etiquetagem", response_class=HTMLResponse, name="query_tagging"
)
def show_tagging_query(request: Request) -> HTMLResponse:
    """Lista os registros do evento de trabalho; aberta a qualquer usuário.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse: Lista ou escolha do evento.
    """
    return pages.show_query(request)


@router.get(
    "/cadastro/teste-e-etiquetagem/etiquetas-usadas",
    name="lookup_used_labels",
    dependencies=[Depends(require_fiscal)],
)
def lookup_used_labels(
    event_id: QueryId,
    first: int = Query(ge=0, le=MAX_INTEGER),
    count: int = Query(ge=1, le=100_000),
    test_id: OptionalQueryId = None,
) -> list[dict]:
    """Lista as etiquetas de uma faixa que já estão em outros testes.

    Usado quando o fiscal adiciona uma faixa de etiquetas: as repetidas ficam
    em vermelho e impedem o envio. Só contam os lotes que servem ao evento, e
    o servidor confere de novo ao gravar.

    Args:
        event_id (int): Evento do teste.
        first (int): Número da primeira etiqueta da faixa.
        count (int): Quantas etiquetas seguem a partir da primeira.
        test_id (int | None): Teste em edição, cujas etiquetas não contam.

    Returns:
        list[dict]: Etiquetas repetidas com `code` (como gravada) e `test_id`.

    Raises:
        HTTPException: Com status 401 sem identidade ou 503 se o banco falhar.
    """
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


@router.get("/consulta/etiqueta", response_class=HTMLResponse, name="query_label")
def show_label_query(
    request: Request,
    number: Annotated[str | None, Query(max_length=60)] = None,
    acronym: Annotated[str, Query(max_length=MAX_BATCH_CODE_LENGTH)] = "",
) -> HTMLResponse:
    """Diz de qual equipamento é a etiqueta vista em campo ou lista as usadas.

    Procura nos lotes do evento escolhido e do grupo dele. Aberta a qualquer
    usuário, como as outras consultas.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        number (str | None): Número da etiqueta, com ou sem o prefixo; vazio
            lista as usadas e None só mostra a busca.
        acronym (str): Prefixo escolhido na lista.

    Returns:
        HTMLResponse: Busca e resultado, ou a escolha do evento.
    """
    context = {
        "query_type": "etiqueta",
        "return_route": "query_label",
        "number": (number or "").strip(),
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
def show_tagging(request: Request, test_id: PathId, edit: bool = False) -> HTMLResponse:
    """Mostra o teste, em leitura ou em edição, que é só da equipe do evento.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        test_id (int): Registro do evento de trabalho.
        edit (bool): Abre em edição; ignorado para quem só consulta.

    Returns:
        HTMLResponse: Detalhe ou escolha do evento.
    """
    return pages.show_record(request, test_id, edit)


@router.post(
    "/consulta/teste-e-etiquetagem/{test_id}",
    response_model=None,
    name="save_query_tagging",
)
def save_tagging_changes(
    request: Request,
    test_id: PathId,
    data: Annotated[TaggingFormData, Form()],
    uploads: AttachmentUploads,
) -> HTMLResponse | RedirectResponse:
    """Valida e grava a edição do teste; só para a equipe do evento.

    Args:
        request (Request): Requisição com a sessão fiscal.
        test_id (int): Registro do evento de trabalho.
        data (TaggingFormData): Campos enviados pelo formulário.
        uploads (list[AttachmentUpload]): Arquivos novos.

    Returns:
        HTMLResponse | RedirectResponse: Edição com o erro ou o registro em leitura.
    """
    return pages.save_changes(request, test_id, data, uploads)


@router.get(
    "/consulta/teste-e-etiquetagem/{test_id}/anexos/{attachment_id}",
    response_class=FileResponse,
    name="query_tagging_attachment",
)
def show_tagging_attachment(
    request: Request, test_id: PathId, attachment_id: PathId
) -> FileResponse:
    """Abre ou baixa um anexo do teste.

    Args:
        request (Request): Requisição com a sessão fiscal.
        test_id (int): Registro do evento de trabalho.
        attachment_id (int): Anexo do registro.

    Returns:
        FileResponse: Arquivo do anexo.
    """
    return pages.show_attachment(request, test_id, attachment_id)


@router.get(
    "/consulta/teste-e-etiquetagem/{test_id}/anexos/{attachment_id}/miniatura",
    response_class=FileResponse,
    name="query_tagging_attachment_thumbnail",
)
def show_tagging_attachment_thumbnail(
    request: Request, test_id: PathId, attachment_id: PathId
) -> FileResponse:
    """Mostra a miniatura de uma imagem anexada.

    Args:
        request (Request): Requisição com a sessão fiscal.
        test_id (int): Registro do evento de trabalho.
        attachment_id (int): Anexo do registro.

    Returns:
        FileResponse: Imagem reduzida.
    """
    return pages.show_attachment(request, test_id, attachment_id, thumbnail=True)
