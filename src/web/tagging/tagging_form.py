"""Dados do formulário de teste e etiquetagem, comuns ao cadastro e à consulta."""

import logging
from contextlib import closing
from decimal import Decimal
from zoneinfo import ZoneInfo

from psycopg import Error

from src.infra.db_handler import DbRow
from src.modules.common.attachment_files import ATTACHMENT_TYPES, INLINE_TYPES
from src.modules.common.models import (
    MAX_ATTACHMENT_BYTES,
    MAX_ATTACHMENTS,
    MAX_UPLOAD_BYTES,
)
from src.modules.events.event_handler import EventHandler
from src.modules.tagging.models import TaggingFormData
from src.modules.tagging.tagging_attachments import TaggingAttachments
from src.modules.tagging.tagging_handler import TaggingHandler

logger = logging.getLogger(__name__)

# DH_CRIACAO é exibido no horário de Brasília.
TIMEZONE = ZoneInfo("America/Sao_Paulo")


def tagging_form_data(
    event_id: int, entity_id: int | None, test_id: int | None = None
) -> dict | None:
    """Coleta: lê do banco o que o formulário de teste e etiquetagem exibe.

    Não interpreta o formulário nem decide o que fazer se o banco falhar:
    quem chama recebe None e escolhe a resposta.

    Args:
        event_id (int): Evento de trabalho em que o teste é registrado.
        entity_id (int | None): Entidade escolhida, ou None.
        test_id (int | None): Teste em edição, cujas emissões não entram em
            `event_frequencies`; None na inclusão.

    Returns:
        dict | None: `event` (local do evento), `team` (fiscais da equipe),
            `options` (listas do banco), `label_batches` (lotes de etiqueta
            que valem no evento), `event_frequencies` (emissões dos outros
            testes do evento), `entity` (linha de TB_ENTIDADE, ou
            None) e `responsibles` (os da entidade no evento); None se o
            banco falhar.
    """
    try:
        with closing(EventHandler()) as events:
            event = events.get_event(event_id)
            team = events.list_team(event_id)
        with closing(TaggingHandler()) as tagging:
            return {
                "event": event,
                "team": team,
                "options": {
                    "profiles": tagging.list_profiles(),
                    "licenses": tagging.list_licenses(),
                    "permissions": tagging.list_permissions(),
                    "equipment_types": tagging.list_equipment_types(),
                    "application_types": tagging.list_application_types(),
                },
                "label_batches": tagging.list_label_batches(event_id),
                "event_frequencies": tagging.list_event_frequencies(event_id, test_id),
                "entity": tagging.get_entity(entity_id) if entity_id else None,
                "responsibles": (
                    tagging.list_responsibles(event_id, entity_id) if entity_id else []
                ),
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
        dict: `event`, `team`, `options`, `chosen_fiscais` (IDs já incluídos),
            `entity` (no formato de entity_json, ou None), `responsibles` (no
            formato de responsible_json), `label_ranges` (de label_ranges),
            `permission_batches` (de permission_batches) e `event_emissions`
            (de event_emissions), `attachment_rules` (de attachment_rules);
            só `form_unavailable` se o banco tiver falhado.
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
        "label_ranges": label_ranges(data.label_codes),
        "permission_batches": permission_batches(form["label_batches"]),
        "event_emissions": event_emissions(form["event_frequencies"]),
        "attachment_rules": attachment_rules(),
    }


def attachment_rules() -> dict[str, object]:
    """Manipulação: descreve para a tela os limites e os tipos dos anexos.

    A tela confere os arquivos antes de enviar; o servidor confere de novo.

    Args:
        None.

    Returns:
        dict[str, object]: `accept` (extensões e tipos para o campo de arquivo),
            `accepted_text` (tipos por extenso), `max_bytes` (por arquivo),
            `max_upload_bytes` (por envio), `max_count` (por teste) e os
            mesmos limites em MB para os textos (`max_mb`, `max_upload_mb`).
    """
    megabyte = 1024 * 1024
    return {
        # Extensões e tipos: com os tipos de imagem e vídeo, o celular oferece a câmera.
        "accept": ",".join(
            [
                *ATTACHMENT_TYPES,
                *dict.fromkeys(kind for kind, *_ in ATTACHMENT_TYPES.values()),
            ]
        ),
        "accepted_text": TaggingAttachments.accepted_text(),
        "max_bytes": MAX_ATTACHMENT_BYTES,
        "max_upload_bytes": MAX_UPLOAD_BYTES,
        "max_count": MAX_ATTACHMENTS,
        "max_mb": MAX_ATTACHMENT_BYTES // megabyte,
        "max_upload_mb": MAX_UPLOAD_BYTES // megabyte,
    }


def attachment_items(rows: list[DbRow]) -> list[dict[str, object]]:
    """Manipulação: prepara os anexos gravados de um teste para a tela.

    Args:
        rows (list[DbRow]): Linhas de TaggingHandler.list_attachments.

    Returns:
        list[dict[str, object]]: `id`, `name`, `size` (texto, como "1,5 MB"),
            `created_at` (horário de Brasília) e `inline` (o navegador abre o
            arquivo numa aba, em vez de baixá-lo).
    """
    return [
        {
            "id": row["ID_TESTE_ETIQUETAGEM_ANEXO"],
            "name": row["NO_ARQUIVO"],
            "size": _size_text(row["QT_TAMANHO_BYTES"]),
            "created_at": row["DH_CRIACAO"].astimezone(TIMEZONE),
            "inline": row["DE_TIPO_CONTEUDO"] in INLINE_TYPES,
        }
        for row in rows
    ]


def _size_text(size: object) -> str:
    """Escreve um tamanho em bytes como o usuário lê.

    Args:
        size (object): QT_TAMANHO_BYTES, que pode ser None.

    Returns:
        str: Texto como "820 KB" ou "1,5 MB"; vazio sem tamanho.
    """
    if not isinstance(size, int):
        return ""
    if size < 1024 * 1024:
        return f"{max(1, round(size / 1024))} KB"
    return f"{size / (1024 * 1024):.1f} MB".replace(".", ",")


def event_emissions(rows: list[DbRow]) -> list[dict[str, object]]:
    """Manipulação: prepara as emissões dos outros testes para a tela.

    A tela calcula a faixa ocupada por cada emissão (frequência central ±
    metade da largura) e avisa quando ela se sobrepõe a outra. O aviso não
    impede o cadastro.

    Args:
        rows (list[DbRow]): Emissões lidas por list_event_frequencies.

    Returns:
        list[dict[str, object]]: `test_id`, `frequency` (MHz) e `bandwidth`
            (kHz), com os números em texto para não perder casas. Ex.:
            {"test_id": 12, "frequency": "2400", "bandwidth": "40000"}.
    """
    return [
        {
            "test_id": row["ID_TESTE_ETIQUETAGEM"],
            "frequency": _as_number(row["VR_FREQUENCIA_MHZ"]),
            "bandwidth": _as_number(row["VR_BW_KHZ"]),
        }
        for row in rows
    ]


def permission_batches(batches: list[DbRow]) -> dict[str, list[list[int]]]:
    """Manipulação: agrupa a numeração dos lotes do evento por permissão.

    A tela mostra a faixa aceita para a permissão escolhida e confere as
    etiquetas antes de enviar; o servidor confere de novo ao gravar.

    Args:
        batches (list[DbRow]): Lotes lidos por list_label_batches.

    Returns:
        dict[str, list[list[int]]]: Para cada CO_PERMISSAO, os pares
            [NU_INICIAL, NU_FINAL] em ordem. Ex.: {"TODOS": [[17001, 21000]]}.
    """
    ranges: dict[str, list[list[int]]] = {}
    for row in sorted(batches, key=lambda row: row["NU_INICIAL"]):
        ranges.setdefault(str(row["CO_PERMISSAO"]), []).append(
            [int(row["NU_INICIAL"]), int(row["NU_FINAL"])]
        )
    return ranges


def label_ranges(labels: list[str]) -> list[list[str]]:
    """Manipulação: agrupa as etiquetas em sequências, como a tela as mostra.

    A tela cadastra as etiquetas por faixa (primeira + quantidade) e mostra
    cada faixa num item só. Etiquetas seguidas, com o mesmo número de dígitos,
    formam uma faixa: "00009" e "00010" sim, "9" e "00010" não.

    Args:
        labels (list[str]): Etiquetas como impressas; vazias, repetidas ou
            não numéricas são mantidas sozinhas, para o servidor recusar.

    Returns:
        list[list[str]]: Faixas em ordem numérica, cada uma com as etiquetas
            em ordem. Ex.: ["00002", "00001", "00031"] vira
            [["00001", "00002"], ["00031"]].
    """
    numeric = sorted(
        {label for label in labels if label.isdigit()},
        key=lambda label: (int(label), len(label)),
    )
    ranges: list[list[str]] = []
    for label in numeric:
        last = ranges[-1][-1] if ranges else None
        if last and len(last) == len(label) and int(last) + 1 == int(label):
            ranges[-1].append(label)
        else:
            ranges.append([label])
    return ranges + [[label] for label in labels if not label.isdigit()]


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
        dict: `id`, `profile`, `name` e `document`.
    """
    return {
        "id": entity["ID_ENTIDADE"],
        "profile": entity["CO_PERFIL"],
        "name": entity["NO_ENTIDADE"],
        "document": entity["CO_DOCUMENTO"] or "",
    }


def responsible_json(responsible: DbRow) -> dict:
    """Converte uma linha de TB_RESPONSAVEL nos nomes usados pela tela.

    Args:
        responsible (DbRow): Linha lida pelo TaggingHandler.

    Returns:
        dict: `id`, `name`, `document`, `foreign` (bool), `phone` e `email`.
    """
    return {
        "id": responsible["ID_RESPONSAVEL"],
        "name": responsible["NO_RESPONSAVEL"],
        "document": responsible["CO_DOCUMENTO"] or "",
        "foreign": bool(responsible["IC_ESTRANGEIRO"]),
        "phone": responsible["CO_TELEFONE"] or "",
        "email": responsible["ED_EMAIL"] or "",
    }


def tagging_form_values(test: DbRow) -> TaggingFormData:
    """Converte o teste gravado nos valores do formulário.

    Args:
        test (DbRow): Teste lido por TaggingHandler.get_test.

    Returns:
        TaggingFormData: Valores no formato que o formulário envia. Os
            responsáveis já vinculados não entram: a tela os desenha a partir
            de tagging_form_data, cada um com seus inputs responsible_*.
    """
    frequencies = test["FREQUENCIAS"]
    # TX_OBSERVACAO é um objeto JSON; um teste antigo pode ter só uma string.
    observation = test["TX_OBSERVACAO"] or {}
    if isinstance(observation, str):
        observation = {"textObservacao": observation}
    return TaggingFormData(
        location=test["DE_LOCAL"],
        fiscal_ids=[str(fiscal) for fiscal in test["FISCAIS"]],
        entity_id=str(test["ID_ENTIDADE"]),
        equipment_type_code=test["CO_TIPO_EQUIPAMENTO"],
        equipment_type_other=str(observation.get("tpEquipamento", "")),
        equipment_quantity=str(test["QT_EQUIPAMENTO"]),
        is_equipment_approved=str(test["IC_EQUIPAMENTO_HOMOLOGADO"]),
        license_code=test["CO_LICENCA"],
        permission_code=test["CO_PERMISSAO"],
        label_codes=list(test["ETIQUETAS"]),
        frequencies_mhz=[_as_number(row["VR_FREQUENCIA_MHZ"]) for row in frequencies],
        bandwidths_khz=[_as_number(row["VR_BW_KHZ"]) for row in frequencies],
        application_type_ids=[str(row["ID_TIPO_APLICACAO"]) for row in frequencies],
        approval_number=str(observation.get("codHomologacao", "")),
        notes=str(observation.get("textObservacao", "")),
    )


def _as_number(value: Decimal) -> str:
    """Escreve um decimal sem zeros à direita, como foi digitado.

    Args:
        value (Decimal): Medida lida do banco, como 12.500.

    Returns:
        str: Número sem notação científica, como "12.5".
    """
    return f"{value.normalize():f}"
