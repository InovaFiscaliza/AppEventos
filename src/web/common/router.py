"""Buscas de entidades e responsáveis, usadas pelo painel de common/partials/entity_fields.html.

O painel é o mesmo nos formulários de teste, emissão suspeita, incidente e UTE.
Os endereços ficam sob o do teste e etiquetagem, o primeiro a usá-lo.
"""

from contextlib import closing

from fastapi import APIRouter, Depends, HTTPException, Query
from psycopg import Error

from src.modules.common.responsible_handler import ResponsibleHandler
from src.modules.session.user_session import UserSession
from src.web.common.access import require_fiscal
from src.web.common.parameters import OptionalQueryId, QueryId
from src.web.common.record_form import entity_json, responsible_json

router = APIRouter(dependencies=[Depends(UserSession().sync)])


@router.get(
    "/cadastro/teste-e-etiquetagem/entidades",
    name="lookup_entities",
    dependencies=[Depends(require_fiscal)],
)
def lookup_entities(
    q: str = Query("", max_length=200),
    event_id: OptionalQueryId = None,
) -> list[dict]:
    """Procura entidades já cadastradas pelo nome ou CPF/CNPJ.

    Com o evento, as já registradas nele vêm primeiro; sem texto, só elas, que
    o formulário oferece antes de o fiscal digitar.

    Args:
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
    term = q.strip()
    lists_event = event_id is not None and not term
    if len(term) < 2 and not lists_event:
        return []
    try:
        with closing(ResponsibleHandler()) as handler:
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


@router.get(
    "/cadastro/teste-e-etiquetagem/responsaveis",
    name="lookup_responsibles",
    dependencies=[Depends(require_fiscal)],
)
def lookup_responsibles(
    event_id: QueryId,
    entity_id: QueryId,
    previous: bool = False,
) -> list[dict]:
    """Lista quem já representa a entidade no evento ou a representou em outros.

    Usado quando o fiscal escolhe uma entidade na busca: os responsáveis já
    vinculados valem para o teste e não precisam ser informados de novo. Os de
    outros eventos são só sugestões: o responsável pode ter mudado.

    Args:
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
    try:
        with closing(ResponsibleHandler()) as handler:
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
    "/cadastro/teste-e-etiquetagem/responsaveis/busca",
    name="search_responsibles",
    dependencies=[Depends(require_fiscal)],
)
def search_responsibles(q: str = Query("", max_length=200)) -> list[dict]:
    """Procura pessoas já cadastradas pelo nome ou CPF/passaporte.

    Qualquer pessoa pode representar a entidade: não se limita às já
    vinculadas a ela (essas vêm de lookup_responsibles).

    Args:
        q (str): Texto digitado; menos de 2 caracteres não busca.

    Returns:
        list[dict]: Até 10 pessoas no formato de responsible_json.

    Raises:
        HTTPException: Com status 401 sem identidade ou 503 se o banco falhar.
    """
    term = q.strip()
    if len(term) < 2:
        return []
    try:
        with closing(ResponsibleHandler()) as handler:
            rows = handler.find_responsibles(term)
    except Error as error:
        raise HTTPException(
            503, "Não foi possível consultar os responsáveis."
        ) from error
    return [responsible_json(row) for row in rows]
