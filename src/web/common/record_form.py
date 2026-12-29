"""Dados de tela comuns aos formulários de registro no evento.

Servem ao teste e etiquetagem, à emissão suspeita e ao incidente, que gravam
entidade, responsáveis e anexos da mesma forma (src/modules/common). O
município é só dos dois últimos.
"""

from decimal import Decimal
from pathlib import PurePosixPath
from zoneinfo import ZoneInfo

from src.infra.db_handler import DbRow
from src.modules.common.attachment_files import (
    ATTACHMENT_TYPES,
    INLINE_TYPES,
    THUMBNAIL_TYPES,
    AttachmentFiles,
)
from src.modules.common.models import (
    MAX_ATTACHMENT_BYTES,
    MAX_ATTACHMENTS,
    MAX_UPLOAD_BYTES,
    EntityFormData,
)
from src.modules.common.municipality_handler import MunicipalityHandler

# DH_CRIACAO e as demais datas são exibidos no horário de Brasília.
TIMEZONE = ZoneInfo("America/Sao_Paulo")


def chosen_entity_id(data: EntityFormData) -> int | None:
    """Manipulação: lê a entidade escolhida no formulário.

    Args:
        data (EntityFormData): Valores do formulário.

    Returns:
        int | None: ID_ENTIDADE escolhido, ou None se vazio ou inválido.
    """
    return int(data.entity_id) if data.entity_id.isdigit() else None


def chosen_fiscal_ids(values: list[str], fiscal_id: int | None) -> set[int | None]:
    """Manipulação: fiscais marcados no formulário.

    Args:
        values (list[str]): Campo `fiscal_ids`.
        fiscal_id (int | None): Fiscal da sessão, já incluído no cadastro novo.

    Returns:
        set[int | None]: IDs enviados ou, sem nenhum, o do fiscal da sessão.
    """
    if not values:
        return {fiscal_id}
    return {int(value) for value in values if value.isdigit()}


def saved_values(row: DbRow) -> dict[str, object]:
    """Manipulação: valores comuns de um registro gravado, para o formulário.

    Args:
        row (DbRow): Registro lido por RecordHandler.get_record.

    Returns:
        dict[str, object]: `entity_id`, `fiscal_ids` e as listas das frequências.
    """
    frequencies = row["FREQUENCIAS"]
    return {
        "entity_id": str(row["ID_ENTIDADE"] or ""),
        "fiscal_ids": [str(fiscal) for fiscal in row["FISCAIS"]],
        "frequencies_mhz": [
            as_number(item["VR_FREQUENCIA_MHZ"]) for item in frequencies
        ],
        "bandwidths_khz": [as_number(item["VR_BW_KHZ"]) for item in frequencies],
        "application_type_ids": [
            str(item["ID_TIPO_APLICACAO"]) for item in frequencies
        ],
    }


def chosen_municipality_code(value: str) -> int | None:
    """Manipulação: código do município escolhido no formulário, se for um.

    Args:
        value (str): Campo `municipality_ibge_code`.

    Returns:
        int | None: CO_MUNICIPIO_IBGE, ou None se vazio ou inválido.
    """
    return int(value) if value.isdigit() and len(value) <= 7 else None


def municipality_options(
    handler: MunicipalityHandler, event_id: int, chosen_code: int | None
) -> list[DbRow]:
    """Coleta: municípios da UF do evento e o escolhido, se for de outra UF.

    Args:
        handler (MunicipalityHandler): Handler do módulo, com a conexão em uso.
        event_id (int): Evento de trabalho.
        chosen_code (int | None): Município escolhido no formulário.

    Returns:
        list[DbRow]: Municípios em ordem de nome; o de outra UF (ponto perto da
            divisa) vai no fim.

    Raises:
        psycopg.Error: Se a consulta ao PostgreSQL falhar.
    """
    municipalities = handler.list_municipalities(event_id)
    listed = {row["CO_MUNICIPIO_IBGE"] for row in municipalities}
    if chosen_code is None or chosen_code in listed:
        return municipalities
    other = handler.get_municipality(chosen_code)
    return [*municipalities, other] if other else municipalities


def entity_json(entity: DbRow) -> dict:
    """Converte uma linha de TB_ENTIDADE nos nomes usados pela tela.

    Args:
        entity (DbRow): Linha lida pelo EntityHandler.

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
        responsible (DbRow): Linha lida pelo ResponsibleHandler.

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


def attachment_rules() -> dict[str, object]:
    """Manipulação: descreve para a tela os limites e os tipos dos anexos.

    A tela confere os arquivos antes de enviar; o servidor confere de novo.

    Args:
        None.

    Returns:
        dict[str, object]: `accept` (extensões e tipos para o campo de arquivo),
            `accepted_text` (tipos por extenso), `max_bytes` (por arquivo),
            `max_upload_bytes` (por envio), `max_count` (por registro) e os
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
        "accepted_text": AttachmentFiles.accepted_text(),
        "max_bytes": MAX_ATTACHMENT_BYTES,
        "max_upload_bytes": MAX_UPLOAD_BYTES,
        "max_count": MAX_ATTACHMENTS,
        "max_mb": MAX_ATTACHMENT_BYTES // megabyte,
        "max_upload_mb": MAX_UPLOAD_BYTES // megabyte,
    }


def attachment_items(rows: list[DbRow], id_column: str) -> list[dict[str, object]]:
    """Manipulação: prepara os anexos gravados de um registro para a tela.

    Args:
        rows (list[DbRow]): Linhas lidas pelo list_attachments do handler.
        id_column (str): Chave do anexo na tabela, como
            "ID_TESTE_ETIQUETAGEM_ANEXO".

    Returns:
        list[dict[str, object]]: `id`, `name`, `size` (texto, como "1,5 MB"),
            `created_at` (horário de Brasília), `inline` (o navegador abre o
            arquivo numa aba, em vez de baixá-lo), `thumbnail` (imagem com
            miniatura gerada pelo servidor) e `extension` (como "PDF", no
            lugar da miniatura dos demais tipos).
    """
    return [
        {
            "id": row[id_column],
            "name": row["NO_ARQUIVO"],
            "size": _size_text(row["QT_TAMANHO_BYTES"]),
            "created_at": row["DH_CRIACAO"].astimezone(TIMEZONE),
            "inline": row["DE_TIPO_CONTEUDO"] in INLINE_TYPES,
            "thumbnail": row["DE_TIPO_CONTEUDO"] in THUMBNAIL_TYPES,
            "extension": PurePosixPath(str(row["NO_ARQUIVO"]))
            .suffix.lstrip(".")
            .upper(),
        }
        for row in rows
    ]


def as_number(value: Decimal) -> str:
    """Escreve um decimal sem zeros à direita, como foi digitado.

    Args:
        value (Decimal): Medida lida do banco, como 12.500.

    Returns:
        str: Número sem notação científica, como "12.5".
    """
    return f"{value.normalize():f}"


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
