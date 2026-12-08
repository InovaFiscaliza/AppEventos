"""Dados do formulário de teste e etiquetagem, comuns ao cadastro e à consulta."""

import logging
from contextlib import closing
from decimal import Decimal
from zoneinfo import ZoneInfo

from psycopg import Error

from src.infra.db_handler import DbRow
from src.modules.events.event_handler import EventHandler
from src.modules.tagging.models import TaggingFormData
from src.modules.tagging.tagging_handler import TaggingHandler

logger = logging.getLogger(__name__)

# DH_CRIACAO é exibido no horário de Brasília.
TIMEZONE = ZoneInfo("America/Sao_Paulo")


def tagging_form_data(event_id: int, entity_id: int | None) -> dict | None:
    """Coleta: lê do banco o que o formulário de teste e etiquetagem exibe.

    Não interpreta o formulário nem decide o que fazer se o banco falhar:
    quem chama recebe None e escolhe a resposta.

    Args:
        event_id (int): Evento de trabalho em que o teste é registrado.
        entity_id (int | None): Entidade escolhida, ou None.

    Returns:
        dict | None: `event` (local do evento), `team` (fiscais da equipe),
            `options` (listas do banco) e `entity` (linha de TB_ENTIDADE, ou
            None); None se o banco falhar.
    """
    try:
        with closing(EventHandler()) as events:
            event = events.get_event(event_id)
        with closing(TaggingHandler()) as tagging:
            return {
                "event": event,
                "team": tagging.list_team(event_id),
                "options": {
                    "profiles": tagging.list_profiles(),
                    "licenses": tagging.list_licenses(),
                    "permissions": tagging.list_permissions(),
                    "equipment_types": tagging.list_equipment_types(),
                    "application_types": tagging.list_application_types(),
                    "bandwidths": tagging.list_bandwidths(),
                },
                "entity": tagging.get_entity(entity_id) if entity_id else None,
            }
    except Error:
        logger.exception("Falha ao carregar o formulário de teste e etiquetagem.")
        return None


def tagging_form_context(
    form: dict | None, data: TaggingFormData, fiscal_id: int | None
) -> dict:
    """Manipulação: prepara para o template os dados lidos por tagging_form_data.

    Args:
        form (dict | None): Resultado de tagging_form_data.
        data (TaggingFormData): Valores do formulário, para marcar os fiscais
            já incluídos.
        fiscal_id (int | None): Fiscal da sessão, incluído num formulário novo.

    Returns:
        dict: `event`, `team`, `options`, `chosen_fiscais` (IDs já incluídos) e
            `entity` (no formato de entity_json, ou None); só
            `form_unavailable` se o banco tiver falhado.
    """
    if form is None:
        return {"form_unavailable": True}
    chosen = {fiscal_id}
    if data.fiscal_ids:
        chosen = {int(value) for value in data.fiscal_ids if value.isdigit()}
    return {
        **form,
        "chosen_fiscais": chosen,
        "entity": entity_json(form["entity"]) if form["entity"] else None,
    }


def chosen_entity_id(data: TaggingFormData) -> int | None:
    """Manipulação: lê a entidade escolhida no formulário.

    Args:
        data (TaggingFormData): Valores do formulário.

    Returns:
        int | None: ID_ENTIDADE escolhido, ou None se vazio ou inválido.
    """
    return int(data.entity_id) if data.entity_id.isdigit() else None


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
