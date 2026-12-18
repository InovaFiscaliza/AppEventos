"""Dados do formulário de emissão suspeita, comuns ao cadastro e à consulta."""

import logging
from contextlib import closing

from psycopg import Error

from src.infra.db_handler import DbRow
from src.modules.emissions.emission_handler import EmissionHandler
from src.modules.emissions.models import EmissionFormData
from src.modules.events.event_handler import EventHandler
from src.web.common.record_form import (
    TIMEZONE,
    as_number,
    attachment_rules,
    entity_json,
    responsible_json,
)

logger = logging.getLogger(__name__)


def emission_form_data(
    event_id: int, entity_id: int | None, municipality_code: int | None = None
) -> dict | None:
    """Coleta: lê do banco o que o formulário de emissão suspeita exibe.

    Não interpreta o formulário nem decide o que fazer se o banco falhar:
    quem chama recebe None e escolhe a resposta.

    Args:
        event_id (int): Evento de trabalho em que a emissão é registrada.
        entity_id (int | None): Entidade escolhida, ou None (a emissão pode
            não ter entidade identificada).
        municipality_code (int | None): Município escolhido. Se for de outra
            UF (ponto perto da divisa), entra no fim da lista de municípios.

    Returns:
        dict | None: `event` (dados do evento), `team` (fiscais da equipe),
            `options` (listas do banco: perfis, tipos de aplicação,
            identificações, situações e municípios da UF do evento, mais o
            escolhido de outra UF), `entity`
            (linha de TB_ENTIDADE, ou None) e `responsibles` (os da entidade
            no evento); None se o banco falhar.
    """
    try:
        with closing(EventHandler()) as events:
            event = events.get_event(event_id)
            team = events.list_team(event_id)
        with closing(EmissionHandler()) as emissions:
            municipalities = emissions.list_municipalities(event_id)
            listed = {row["CO_MUNICIPIO_IBGE"] for row in municipalities}
            if municipality_code and municipality_code not in listed:
                other = emissions.get_municipality(municipality_code)
                municipalities += [other] if other else []
            return {
                "event": event,
                "team": team,
                "options": {
                    "profiles": emissions.list_profiles(),
                    "application_types": emissions.list_application_types(),
                    "identifications": emissions.list_identifications(),
                    "statuses": emissions.list_statuses(),
                    "municipalities": municipalities,
                },
                "entity": emissions.get_entity(entity_id) if entity_id else None,
                "responsibles": (
                    emissions.list_responsibles(event_id, entity_id)
                    if entity_id
                    else []
                ),
            }
    except Error:
        logger.exception("Falha ao carregar o formulário de emissão suspeita.")
        return None


def chosen_municipality_code(data: EmissionFormData) -> int | None:
    """Manipulação: código do município escolhido no formulário, se for um.

    Args:
        data (EmissionFormData): Valores do formulário.

    Returns:
        int | None: CO_MUNICIPIO_IBGE, ou None se vazio ou inválido.
    """
    value = data.municipality_ibge_code
    return int(value) if value.isdigit() and len(value) <= 7 else None


def emission_form_context(
    form: dict | None, data: EmissionFormData, fiscal_id: int | None
) -> dict:
    """Manipulação: prepara para o template os dados lidos por emission_form_data.

    Args:
        form (dict | None): Resultado de emission_form_data.
        data (EmissionFormData): Valores do formulário, para marcar os fiscais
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


def emission_query_items(
    rows: list[DbRow], options: dict[str, list[DbRow]]
) -> list[dict[str, object]]:
    """Manipulação: prepara as emissões do evento para os cartões da consulta.

    Args:
        rows (list[DbRow]): Emissões lidas por EmissionHandler.list_emissions.
        options (dict[str, list[DbRow]]): `identifications`, `statuses` e
            `municipalities`, para trocar os códigos pelas descrições.

    Returns:
        list[dict[str, object]]: Cada emissão com `identification`, `status`,
            `municipality` (texto como "Niterói/RJ") e `emitted_at` (horário
            de Brasília). Um código sem descrição aparece como está.
    """
    identifications = {
        row["CO_IDENTIFICACAO"]: row["DE_IDENTIFICACAO"]
        for row in options["identifications"]
    }
    statuses = {row["CO_SITUACAO"]: row["DE_SITUACAO"] for row in options["statuses"]}
    municipalities = {
        row["CO_MUNICIPIO_IBGE"]: f"{row['NO_MUNICIPIO']}/{row['SG_UF']}"
        for row in options["municipalities"]
    }
    return [
        {
            **row,
            "identification": identifications.get(
                row["CO_IDENTIFICACAO"], row["CO_IDENTIFICACAO"]
            ),
            "status": statuses.get(row["CO_SITUACAO"], row["CO_SITUACAO"]),
            "municipality": municipalities.get(row["CO_MUNICIPIO_IBGE"], ""),
            "emitted_at": row["DH_EMISSAO"].astimezone(TIMEZONE),
        }
        for row in rows
    ]


def emission_form_values(emission: DbRow) -> EmissionFormData:
    """Converte a emissão gravada nos valores do formulário.

    Args:
        emission (DbRow): Emissão lida por EmissionHandler.get_emission.

    Returns:
        EmissionFormData: Valores no formato que o formulário envia. Os
            responsáveis já vinculados não entram: a tela os desenha a partir
            de emission_form_data, cada um com seus inputs responsible_*.
    """
    frequencies = emission["FREQUENCIAS"]
    entity_id = emission["ID_ENTIDADE"]
    return EmissionFormData(
        emitted_at=emission["DH_EMISSAO"]
        .astimezone(TIMEZONE)
        .strftime("%Y-%m-%dT%H:%M"),
        notes=emission["TX_OBSERVACAO"] or "",
        municipality_ibge_code=str(emission["CO_MUNICIPIO_IBGE"]),
        location=emission["DE_LOCAL_REGIAO"],
        latitude=as_number(emission["VR_LATITUDE"]),
        longitude=as_number(emission["VR_LONGITUDE"]),
        fiscal_ids=[str(fiscal) for fiscal in emission["FISCAIS"]],
        entity_id="" if entity_id is None else str(entity_id),
        identification_code=emission["CO_IDENTIFICACAO"],
        is_interferer=str(emission["IC_INTERFERENTE"]),
        ute_code=emission["CO_UTE"] or "",
        status_code=emission["CO_SITUACAO"],
        frequencies_mhz=[as_number(row["VR_FREQUENCIA_MHZ"]) for row in frequencies],
        bandwidths_khz=[as_number(row["VR_BW_KHZ"]) for row in frequencies],
        application_type_ids=[str(row["ID_TIPO_APLICACAO"]) for row in frequencies],
    )
