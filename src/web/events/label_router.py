"""Lotes e arte das etiquetas, na página do evento e na do grupo."""

from base64 import b64encode
from contextlib import closing
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from psycopg import Error

from src.infra.db_handler import DbRow
from src.modules.arts.label_identity import LabelIdentity
from src.modules.arts.models import ArtError
from src.modules.events.models import (
    EventPermissions,
)
from src.modules.session.user_session import UserSession
from src.modules.tagging.label_art_registration import LabelArtRegistration
from src.modules.tagging.label_batch_handler import LabelBatchHandler
from src.modules.tagging.label_batch_registration import LabelBatchRegistration
from src.modules.tagging.models import (
    MAX_BATCH_CODE_LENGTH,
    LabelBatch,
    LabelBatchFormData,
    TaggingError,
)
from src.web.common.access import fetch_permissions, require_fiscal
from src.web.common.notices import notify
from src.web.common.parameters import PathId
from src.web.events.event_detail import event_detail_context, load_event
from src.web.events.label_images import LabelImages
from src.web.layout.rendering import render_page

# Depends(...) roda antes de toda rota deste roteador: confere a identidade
# enviada pelo NGINX e atualiza a sessão (fiscal_id, perfil, etc.).
router = APIRouter(dependencies=[Depends(UserSession().sync)])

_DELETION_REFUSED = "As etiquetas não foram excluídas"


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
    if not fetch_permissions(request).can_create_event():
        raise HTTPException(403, "Só administradores desenham etiquetas.")
    try:
        art = LabelIdentity.parse(identity).build_art(images.get("image", b""))
    except ArtError as error:
        raise HTTPException(400, str(error)) from error
    encoded = b64encode(art.content).decode() if art and art.content else ""
    return render_page(
        request,
        "events/label_preview.html",
        {
            "code": " ".join(code.split()),
            "number": number,
            "is_forbidden": is_forbidden,
            "art": art,
            "art_url": f"data:image/png;base64,{encoded}",
        },
    )


@router.post(
    "/consulta/evento/{event_id}/lotes", response_model=None, name="save_label_batch"
)
def save_label_batch(
    request: Request, event_id: PathId, data: Annotated[LabelBatchFormData, Form()]
) -> HTMLResponse | RedirectResponse:
    """Cadastra um lote de etiquetas no evento ou no grupo dele.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        event_id (int): Evento em que o lote é cadastrado.
        data (LabelBatchFormData): Campos do formulário Novo lote.

    Returns:
        HTMLResponse | RedirectResponse: A página do evento com o erro e os
            valores digitados, ou redirecionamento a ela com o aviso.

    Raises:
        HTTPException: As de _load_batch_event, ou 503 se o banco falhar.
    """
    permissions, event = _load_batch_event(request, event_id)
    try:
        LabelBatchRegistration().register(data, event_id, event["ID_GRUPO_EVENTO"])
    except TaggingError as error:
        context = event_detail_context(
            request,
            event,
            permissions,
            batch_form=data,
            batch_error=str(error),
            read_only=False,
        )
        return render_page(
            request,
            "events/event_query_detail.html",
            context,
            status_code=503 if error.unavailable else 400,
        )
    notify(
        request,
        "Etiquetas cadastradas",
        "A numeração foi gravada e já aparece na lista de lotes.",
    )
    # Os lotes ficam no modo de edição, para onde a página volta.
    return RedirectResponse(f"../{event_id}?edit=1", status_code=303)


@router.post(
    "/consulta/evento/{event_id}/lotes/excluir",
    response_model=None,
    name="delete_event_label_batches",
)
def delete_event_label_batches(request: Request, event_id: PathId) -> RedirectResponse:
    """Exclui todas as etiquetas do evento: artes e faixas dele.

    Os lotes gerais do grupo ficam: são excluídos na página do grupo.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        event_id (int): Evento.

    Returns:
        RedirectResponse: A página do evento, com o resultado ou a recusa.

    Raises:
        HTTPException: As de _load_batch_event.
    """
    _, event = _load_batch_event(request, event_id)
    _delete_all_batches(request, event_id, event["ID_GRUPO_EVENTO"])
    return RedirectResponse(f"../../{event_id}?edit=1", status_code=303)


@router.post(
    "/consulta/grupo-de-eventos/{group_id}/lotes/excluir",
    response_model=None,
    name="delete_group_label_batches",
)
def delete_group_label_batches(request: Request, group_id: PathId) -> RedirectResponse:
    """Exclui todas as etiquetas do grupo: artes e faixas de todas as sedes.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        group_id (int): ID_GRUPO_EVENTO.

    Returns:
        RedirectResponse: A página do grupo em edição, com o resultado ou a
            recusa.

    Raises:
        HTTPException: As de _check_group_batches.
    """
    _check_group_batches(request)
    _delete_all_batches(request, None, group_id)
    return RedirectResponse(f"../../{group_id}?edit=1", status_code=303)


@router.post(
    "/consulta/grupo-de-eventos/{group_id}/lotes/{batch_id}/excluir",
    response_model=None,
    name="delete_group_label_batch",
)
def delete_group_label_batch(
    request: Request, group_id: PathId, batch_id: PathId
) -> RedirectResponse:
    """Exclui um modelo do grupo (arte e faixas), inclusive o de uma sede.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        group_id (int): ID_GRUPO_EVENTO.
        batch_id (int): Um dos lotes do modelo.

    Returns:
        RedirectResponse: A página do grupo em edição, com o resultado ou a
            recusa.

    Raises:
        HTTPException: As de _check_group_batches.
    """
    _check_group_batches(request)
    try:
        batches = LabelBatchRegistration().delete_model(batch_id, None, group_id)
    except TaggingError as error:
        notify(request, _DELETION_REFUSED, str(error), kind="falha")
    else:
        notify(
            request,
            "Etiquetas excluídas",
            f"A arte e as faixas de {batches[0].title} foram excluídas.",
        )
    # As lixeiras ficam no modo de edição, para onde a página volta.
    return RedirectResponse(f"../../../{group_id}?edit=1", status_code=303)


@router.get(
    "/consulta/evento/{event_id}/lotes/{batch_id}/arte",
    response_class=HTMLResponse,
    name="label_art",
)
def show_label_art(
    request: Request, event_id: PathId, batch_id: PathId
) -> HTMLResponse:
    """Mostra a arte das etiquetas de um lote, para desenhar, enviar ou ajustar.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        event_id (int): Evento de cuja página partiu o pedido.
        batch_id (int): Lote.

    Returns:
        HTMLResponse: Página da arte.

    Raises:
        HTTPException: As de _load_batch_event e _load_art_batches.
    """
    _, event = _load_batch_event(request, event_id)
    batches = _load_art_batches(batch_id, event_id, event["ID_GRUPO_EVENTO"])
    return render_page(
        request, "events/label_art.html", _label_art_context(batches, event_id=event_id)
    )


@router.get(
    "/consulta/grupo-de-eventos/{group_id}/lotes/{batch_id}/arte",
    response_class=HTMLResponse,
    name="group_label_art",
)
def show_group_label_art(
    request: Request, group_id: PathId, batch_id: PathId
) -> HTMLResponse:
    """Mostra a arte de um lote do grupo, inclusive os ligados a uma sede.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        group_id (int): ID_GRUPO_EVENTO.
        batch_id (int): Lote.

    Returns:
        HTMLResponse: Página da arte.

    Raises:
        HTTPException: As de _check_group_batches e _load_art_batches.
    """
    _check_group_batches(request)
    batches = _load_art_batches(batch_id, None, group_id)
    return render_page(
        request, "events/label_art.html", _label_art_context(batches, group_id=group_id)
    )


@router.post(
    "/consulta/evento/{event_id}/lotes/{batch_id}/arte",
    response_model=None,
    name="save_label_art",
)
def save_label_art(
    request: Request,
    event_id: PathId,
    batch_id: PathId,
    images: LabelImages,
    label_identity: Annotated[str, Form()] = "",
) -> HTMLResponse | RedirectResponse:
    """Grava a aparência das etiquetas do lote e dos do mesmo modelo.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        event_id (int): Evento de cuja página partiu o pedido.
        batch_id (int): Lote.
        images (dict[str, bytes]): Arquivo novo em `label_image`, se enviado.
        label_identity (str): Aparência em JSON (LabelIdentity).

    Returns:
        HTMLResponse | RedirectResponse: A página com o motivo da recusa, ou
            redirecionamento à página do evento.

    Raises:
        HTTPException: As de _load_batch_event e _load_art_batches.
    """
    _, event = _load_batch_event(request, event_id)
    batches = _load_art_batches(batch_id, event_id, event["ID_GRUPO_EVENTO"])
    return _save_art(request, batches, label_identity, images, event_id=event_id)


@router.post(
    "/consulta/grupo-de-eventos/{group_id}/lotes/{batch_id}/arte",
    response_model=None,
    name="save_group_label_art",
)
def save_group_label_art(
    request: Request,
    group_id: PathId,
    batch_id: PathId,
    images: LabelImages,
    label_identity: Annotated[str, Form()] = "",
) -> HTMLResponse | RedirectResponse:
    """Grava a aparência das etiquetas de um lote do grupo e dos do mesmo modelo.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        group_id (int): ID_GRUPO_EVENTO.
        batch_id (int): Lote.
        images (dict[str, bytes]): Arquivo novo em `label_image`, se enviado.
        label_identity (str): Aparência em JSON (LabelIdentity).

    Returns:
        HTMLResponse | RedirectResponse: A página com o motivo da recusa, ou
            redirecionamento à página do grupo em edição.

    Raises:
        HTTPException: As de _check_group_batches e _load_art_batches.
    """
    _check_group_batches(request)
    batches = _load_art_batches(batch_id, None, group_id)
    return _save_art(request, batches, label_identity, images, group_id=group_id)


# Depois da rota da arte, que tem o mesmo formato de endereço.
@router.post(
    "/consulta/evento/{event_id}/lotes/{batch_id}/{operation}",
    response_model=None,
    name="change_label_batch",
)
def change_label_batch(
    request: Request,
    event_id: PathId,
    batch_id: PathId,
    operation: Literal["ligar", "desligar", "excluir"],
) -> RedirectResponse:
    """Liga o lote de sede ao evento, desliga-o ou o exclui.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        event_id (int): Evento de cuja página partiu o pedido.
        batch_id (int): Lote.
        operation (str): `ligar`, `desligar` ou `excluir`.

    Returns:
        RedirectResponse: A página do evento, com o resultado ou a recusa.

    Raises:
        HTTPException: As de _load_batch_event.
    """
    _, event = _load_batch_event(request, event_id)
    registration = LabelBatchRegistration()
    change, title, done = {
        "ligar": (registration.link, "Lote ligado", "já pode ser usado neste evento"),
        "desligar": (registration.unlink, "Lote desligado", "voltou a aguardar a sede"),
        "excluir": (
            lambda batch_id, event: registration.delete_model(
                batch_id, event_id, event["ID_GRUPO_EVENTO"]
            )[0],
            "Etiquetas excluídas",
            "foi excluído, com a arte e as outras faixas do mesmo modelo",
        ),
    }[operation]
    try:
        batch = change(batch_id, event)
    except TaggingError as error:
        notify(request, "O lote não foi alterado", str(error), kind="falha")
    else:
        notify(request, title, f"O lote {batch.title} {done}.")
    return RedirectResponse(f"../../../{event_id}?edit=1", status_code=303)


@router.get("/consulta/etiquetas/arte/{art_id}", name="label_art_image")
def show_label_art_image(request: Request, art_id: PathId) -> Response:
    """Entrega a imagem de uma arte, usada nos desenhos das etiquetas.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        art_id (int): ID_ARTE_ETIQUETA.

    Returns:
        Response: Imagem PNG. Pode ficar guardada no navegador, porque a troca
            da arte cria outro identificador.

    Raises:
        HTTPException: Com status 401 sem identidade, 404 se a arte não existir
            ou 503 se o banco falhar.
    """
    require_fiscal(request)
    try:
        with closing(LabelBatchHandler()) as handler:
            content = handler.get_art_image(art_id)
    except Error as error:
        raise HTTPException(503, "Não foi possível consultar a arte.") from error
    if content is None:
        raise HTTPException(404, "Arte não encontrada.")
    return Response(
        content,
        media_type="image/png",
        headers={"Cache-Control": "private, max-age=31536000, immutable"},
    )


def _load_batch_event(
    request: Request, event_id: int
) -> tuple[EventPermissions, DbRow]:
    """Coleta: lê o evento e confere se o usuário pode mudar os lotes dele.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        event_id (int): Identificador do evento.

    Returns:
        tuple[EventPermissions, DbRow]: Permissões vigentes e evento ativo.

    Raises:
        HTTPException: Com status 401 sem identidade, 403 fora dos modos
            Administrador e Desenvolvedor, 404 se o evento não existir, 409 se
            estiver desativado ou 503 se o banco falhar.
    """
    permissions = fetch_permissions(request)
    event = load_event(event_id)
    if event["IC_ATIVO"] != 1:
        raise HTTPException(409, "O evento está desativado e não pode ser editado.")
    if not permissions.can_manage_label_batches():
        raise HTTPException(403, "Seu perfil não permite alterar lotes de etiquetas.")
    return permissions, event


def _check_group_batches(request: Request) -> EventPermissions:
    """Confere se o usuário pode mudar os lotes de um grupo.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        EventPermissions: Permissões vigentes.

    Raises:
        HTTPException: Com status 401 sem identidade, 403 fora dos modos
            Administrador e Desenvolvedor ou 503 se o banco falhar.
    """
    permissions = fetch_permissions(request)
    if not permissions.can_manage_label_batches():
        raise HTTPException(403, "Seu perfil não permite alterar lotes de etiquetas.")
    return permissions


def _delete_all_batches(
    request: Request, event_id: int | None, group_id: int | None
) -> None:
    """Ação: apaga todas as etiquetas da página e avisa o resultado.

    Args:
        request (Request): Requisição com a sessão do fiscal.
        event_id (int | None): Evento da página; None na página do grupo.
        group_id (int | None): Grupo do evento, ou o grupo da página.

    Returns:
        None.
    """
    try:
        count = LabelBatchRegistration().delete_all(event_id, group_id)
    except TaggingError as error:
        notify(request, _DELETION_REFUSED, str(error), kind="falha")
        return
    deleted = "lote foi excluído" if count == 1 else "lotes foram excluídos"
    notify(request, "Etiquetas excluídas", f"{count} {deleted}, com as artes.")


def _save_art(
    request: Request,
    batches: list[LabelBatch],
    identity: str,
    images: dict[str, bytes],
    *,
    event_id: int | None = None,
    group_id: int | None = None,
) -> HTMLResponse | RedirectResponse:
    """Ação: grava a arte e volta à página do evento ou do grupo.

    Args:
        request (Request): Requisição com a sessão do fiscal.
        batches (list[LabelBatch]): Lotes de _load_art_batches.
        identity (str): Aparência em JSON (LabelIdentity).
        images (dict[str, bytes]): Arquivo novo em `label_image`, se enviado.
        event_id (int | None): Evento, quando a página parte dele.
        group_id (int | None): Grupo, quando a página parte da consulta dele.

    Returns:
        HTMLResponse | RedirectResponse: A página com o motivo da recusa, ou
            redirecionamento à página de origem.
    """
    try:
        LabelArtRegistration().save(identity, images.get("label_image", b""), batches)
    except TaggingError as error:
        context = _label_art_context(batches, event_id=event_id, group_id=group_id)
        return render_page(
            request,
            "events/label_art.html",
            {**context, "identity": identity, "error": str(error)},
            status_code=503 if error.unavailable else 400,
        )
    notify(
        request,
        "Arte atualizada",
        f"As etiquetas do lote {batches[0].title} já usam a nova aparência.",
    )
    return RedirectResponse(f"../../../{event_id or group_id}?edit=1", status_code=303)


def _load_art_batches(
    batch_id: int, event_id: int | None, group_id: int | None
) -> list[LabelBatch]:
    """Coleta: lê o lote e os outros do mesmo modelo, que dividem a arte.

    Args:
        batch_id (int): Lote.
        event_id (int | None): Evento da página; None na página do grupo.
        group_id (int | None): Grupo do evento, ou o grupo consultado.

    Returns:
        list[LabelBatch]: O lote pedido primeiro.

    Raises:
        HTTPException: Com status 404 se o lote não for deste evento nem do
            grupo, ou 503 se o banco falhar.
    """
    try:
        return LabelArtRegistration().find_models(batch_id, event_id, group_id)
    except TaggingError as error:
        raise HTTPException(503 if error.unavailable else 404, str(error)) from error


def _label_art_context(
    batches: list[LabelBatch],
    *,
    event_id: int | None = None,
    group_id: int | None = None,
) -> dict:
    """Manipulação: monta o contexto da página da arte.

    Args:
        batches (list[LabelBatch]): Lotes de _load_art_batches.
        event_id (int | None): Evento, quando a página parte dele.
        group_id (int | None): Grupo, quando a página parte da consulta dele.

    Returns:
        dict: Contexto de events/label_art.html, sem `error`.
    """
    return {
        "query_type": "evento",
        "event_id": event_id,
        "group_id": group_id,
        "batches": batches,
        "art": batches[0].art,
        "identity": LabelIdentity.from_art(batches[0].art).model_dump_json(),
    }
