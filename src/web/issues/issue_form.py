"""Dados do formulário de incidente, comuns ao cadastro e à consulta."""

import logging
from contextlib import closing

from psycopg import Error

from src.infra.db_handler import DbRow
from src.modules.events.event_handler import EventHandler
from src.modules.issues.issue_handler import IssueHandler
from src.modules.issues.models import IssueFormData
from src.web.common.record_form import (
    TIMEZONE,
    as_number,
    attachment_rules,
    entity_json,
    municipality_options,
    responsible_json,
)

logger = logging.getLogger(__name__)


def issue_form_data(
    event_id: int, entity_id: int | None = None, municipality_code: int | None = None
) -> dict | None:
    """Coleta: lê do banco o que o formulário de incidente exibe.

    Não interpreta o formulário nem decide o que fazer se o banco falhar:
    quem chama recebe None e escolhe a resposta.

    Args:
        event_id (int): Evento de trabalho em que o incidente é registrado.
        entity_id (int | None): Entidade escolhida, ou None (o incidente pode
            não ter entidade identificada).
        municipality_code (int | None): Município escolhido, que pode ser de
            outra UF.

    Returns:
        dict | None: `event` (dados do evento), `team` (fiscais da equipe),
            `options` (listas do banco: perfis, tipos de aplicação, tipos de
            incidente, situações e municípios), `entity` (linha de TB_ENTIDADE,
            ou None) e `responsibles` (os da entidade no evento); None se o
            banco falhar.
    """
    try:
        with closing(EventHandler()) as events:
            event = events.get_event(event_id)
            team = events.list_team(event_id)
        with closing(IssueHandler()) as issues:
            return {
                "event": event,
                "team": team,
                "options": {
                    "profiles": issues.list_profiles(),
                    "application_types": issues.list_application_types(),
                    "types": issues.list_types(),
                    "statuses": issues.list_statuses(),
                    "municipalities": municipality_options(
                        issues, event_id, municipality_code
                    ),
                },
                "entity": issues.get_entity(entity_id) if entity_id else None,
                "responsibles": (
                    issues.list_responsibles(event_id, entity_id) if entity_id else []
                ),
            }
    except Error:
        logger.exception("Falha ao carregar o formulário de incidente.")
        return None


def issue_form_context(
    form: dict | None, data: IssueFormData, fiscal_id: int | None
) -> dict:
    """Manipulação: prepara para o template os dados lidos por issue_form_data.

    Args:
        form (dict | None): Resultado de issue_form_data.
        data (IssueFormData): Valores do formulário, para marcar os fiscais
            já incluídos.
        fiscal_id (int | None): Fiscal da sessão, incluído num formulário novo.

    Returns:
        dict: `event`, `team`, `options`, `chosen_fiscais` (IDs já incluídos),
            `entity` (no formato de entity_json, ou None), `responsibles` (no
            formato de responsible_json) e `attachment_rules`; só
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
        "responsibles": [responsible_json(row) for row in form["responsibles"]],
        "attachment_rules": attachment_rules(),
    }


def issue_query_items(
    rows: list[DbRow], options: dict[str, list[DbRow]]
) -> list[dict[str, object]]:
    """Manipulação: prepara os incidentes do evento para os cartões da consulta.

    Args:
        rows (list[DbRow]): Incidentes lidos por IssueHandler.list_issues.
        options (dict[str, list[DbRow]]): `types`, `statuses` e
            `municipalities`, para trocar os códigos pelas descrições.

    Returns:
        list[dict[str, object]]: Cada incidente com `type`, `status`,
            `municipality` (texto como "Niterói/RJ") e `created_at` (horário
            de Brasília). Um código sem descrição aparece como está.
    """
    types = {
        row["CO_TIPO_INCIDENTE"]: row["DE_TIPO_INCIDENTE"] for row in options["types"]
    }
    statuses = {row["CO_SITUACAO"]: row["DE_SITUACAO"] for row in options["statuses"]}
    municipalities = {
        row["CO_MUNICIPIO_IBGE"]: f"{row['NO_MUNICIPIO']}/{row['SG_UF']}"
        for row in options["municipalities"]
    }
    return [
        {
            **row,
            "type": types.get(row["CO_TIPO_INCIDENTE"], row["CO_TIPO_INCIDENTE"]),
            "status": statuses.get(row["CO_SITUACAO"], row["CO_SITUACAO"]),
            "municipality": municipalities.get(row["CO_MUNICIPIO_IBGE"], ""),
            "created_at": row["DH_CRIACAO"].astimezone(TIMEZONE),
        }
        for row in rows
    ]


def issue_form_values(issue: DbRow) -> IssueFormData:
    """Converte o incidente gravado nos valores do formulário.

    Args:
        issue (DbRow): Incidente lido por IssueHandler.get_issue.

    Returns:
        IssueFormData: Valores no formato que o formulário envia. Os
            responsáveis já vinculados não entram: a tela os desenha a partir
            de issue_form_data, cada um com seus inputs responsible_*.
    """
    frequencies = issue["FREQUENCIAS"]
    return IssueFormData(
        notes=issue["TX_OBSERVACAO"],
        municipality_ibge_code=str(issue["CO_MUNICIPIO_IBGE"]),
        location=issue["DE_LOCAL"],
        latitude=as_number(issue["VR_LATITUDE"]),
        longitude=as_number(issue["VR_LONGITUDE"]),
        fiscal_ids=[str(fiscal) for fiscal in issue["FISCAIS"]],
        entity_id=str(issue["ID_ENTIDADE"] or ""),
        type_code=issue["CO_TIPO_INCIDENTE"],
        status_code=issue["CO_SITUACAO"],
        frequencies_mhz=[as_number(row["VR_FREQUENCIA_MHZ"]) for row in frequencies],
        bandwidths_khz=[as_number(row["VR_BW_KHZ"]) for row in frequencies],
        application_type_ids=[str(row["ID_TIPO_APLICACAO"]) for row in frequencies],
    )
