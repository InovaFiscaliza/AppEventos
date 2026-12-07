"""Dados do formulário de teste e etiquetagem, comuns ao cadastro e à consulta."""

import logging
from contextlib import closing
from zoneinfo import ZoneInfo

from fastapi import Request
from psycopg import Error

from src.infra.db_handler import DbRow
from src.modules.events.event_handler import EventHandler
from src.modules.tagging.models import TaggingFormData
from src.modules.tagging.tagging_handler import TaggingHandler

logger = logging.getLogger(__name__)

# DH_CRIACAO é exibido no horário de Brasília.
TIMEZONE = ZoneInfo("America/Sao_Paulo")


def tagging_form_data(request: Request, event_id: int, data: TaggingFormData | None = None) -> dict:
    """Lê do banco o que o formulário de teste e etiquetagem exibe.

    Args:
        request (Request): Requisição com o fiscal da sessão.
        event_id (int): Evento de trabalho em que o teste será registrado.
        data (TaggingFormData | None): Valores do formulário, para reapresentar
            os fiscais e a entidade escolhidos.

    Returns:
        dict: `event` (local do evento), `team` (fiscais da equipe),
            `options` (listas do banco), `chosen_fiscais` (IDs já incluídos) e
            `entity` (entidade escolhida, ou None); ou `form_unavailable` se o
            banco falhar.
    """
    fiscal_id = request.session.get("fiscal_id")
    chosen = {fiscal_id}
    if data is not None and data.fiscal_ids:
        chosen = {int(value) for value in data.fiscal_ids if value.isdigit()}
    try:
        with closing(EventHandler()) as events:
            event = events.get_event(event_id)
        with closing(TaggingHandler()) as tagging:
            options = tagging.list_options()
            team = tagging.list_team(event_id)
            entity = None
            if data is not None and data.entity_id.isdigit():
                entity = tagging.get_entity(int(data.entity_id))
    except Error:
        logger.exception("Falha ao carregar o formulário de teste e etiquetagem.")
        return {"form_unavailable": True}
    return {
        "event": event,
        "team": team,
        "options": options,
        "chosen_fiscais": chosen,
        "entity": entity_json(entity) if entity else None,
    }


def entity_json(entity: DbRow) -> dict:
    """Converte uma linha de TB_ENTIDADE nos nomes usados pela tela.

    Args:
        entity (DbRow): Linha lida pelo TaggingHandler.

    Returns:
        dict: `id`, `profile`, `name`, `document`, `contact`, `phone` e `email`.
    """
    return {
        "id": entity["ID_ENTIDADE"],
        "profile": entity["CO_PERFIL"],
        "name": entity["NO_ENTIDADE"],
        "document": entity["CO_CPF_CNPJ"] or "",
        "contact": entity["NO_RESPONSAVEL_CONTATO"] or "",
        "phone": entity["CO_TELEFONE"] or "",
        "email": entity["ED_EMAIL"] or "",
    }
