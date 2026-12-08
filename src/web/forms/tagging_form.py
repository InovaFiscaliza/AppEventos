"""Dados do formulário de teste e etiquetagem, comuns ao cadastro e à consulta."""

import logging
from contextlib import closing
from decimal import Decimal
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


def tagging_form_data(
    request: Request, event_id: int, data: TaggingFormData | None = None
) -> dict:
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
            options = {
                "profiles": tagging.list_profiles(),
                "licenses": tagging.list_licenses(),
                "permissions": tagging.list_permissions(),
                "equipment_types": tagging.list_equipment_types(),
                "application_types": tagging.list_application_types(),
                "bandwidths": tagging.list_bandwidths(),
            }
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


def tagging_form_values(test: DbRow) -> TaggingFormData:
    """Converte o teste gravado nos valores do formulário.

    Args:
        test (DbRow): Teste lido por TaggingHandler.get_test.

    Returns:
        TaggingFormData: Valores no formato que o formulário envia.
    """
    frequencies = test["FREQUENCIAS"]
    return TaggingFormData(
        location=test["DE_LOCAL"],
        fiscal_ids=[str(fiscal) for fiscal in test["FISCAIS"]],
        entity_id=str(test["ID_ENTIDADE"]),
        equipment_type=test["DE_TIPO_EQUIPAMENTO"] or "",
        quantity=str(test["QT_EQUIPAMENTO"]),
        type_approved=str(test["IC_EQUIPAMENTO_HOMOLOGADO"]),
        license=test["CO_LICENCA"],
        permission=test["CO_PERMISSAO"],
        labels=list(test["ETIQUETAS"]),
        frequencies=[_as_number(row["VR_FREQUENCIA_MHZ"]) for row in frequencies],
        bandwidth_ids=[str(row["ID_BW"]) for row in frequencies],
        application_type_ids=[str(row["ID_TIPO_APLICACAO"]) for row in frequencies],
        notes=test["TX_OBSERVACAO"] or "",
    )


def _as_number(value: Decimal) -> str:
    """Escreve um decimal sem zeros à direita, como foi digitado.

    Args:
        value (Decimal): Medida lida do banco, como 12.500.

    Returns:
        str: Número sem notação científica, como "12.5".
    """
    return f"{value.normalize():f}"
